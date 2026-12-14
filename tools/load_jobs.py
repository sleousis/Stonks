"""Read times of the API while lab runs work inside it, on the seeded e2e
stack (docs/capacity.md "Reads beside running jobs"). No network, and never
the real lake.

    uv run python -m tools.load_jobs                    # both targets, warns on a miss
    uv run python -m tools.load_jobs --workers          # the jobs on lab workers instead
    uv run python -m tools.load_jobs --strict           # exit 1 on a miss

One server, three rounds:

1. One signed-in person reads the console's pages. Nothing else runs.
2. One lab run runs and 4 clients read without a pause of note: p95 under
   100 ms (REQ-OPS-PERF-3).
3. Two lab runs run and 10 signed-in people read, about one page a second each:
   p95 within 1.5 times round 1 (REQ-API-OPS-7).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from tools.api_load import LoadResult, run_load

LAB_CLIENTS = 4
LAB_P95_MS = 100.0
PEOPLE = 10
JOBS = 2
PEOPLE_RATIO = 1.5


@dataclass(frozen=True)
class JobsReport:
    one_person: LoadResult
    during_one_job: LoadResult
    during_two_jobs: LoadResult
    #: Status of every lab run when its round ended: a round only counts
    #: while its jobs still ran.
    jobs: tuple[str, ...]

    @property
    def people_ratio(self) -> float:
        """p95 with ten people and two jobs over one person's p95."""
        base = self.one_person.p95_ms
        return self.during_two_jobs.p95_ms / base if base else float("inf")


def missed(report: JobsReport) -> list[str]:
    """Every target the run did not keep, in plain words."""
    out = []
    rounds = (report.one_person, report.during_one_job, report.during_two_jobs)
    if errors := sum(r.errors for r in rounds):
        out.append(f"{errors} requests failed")
    if set(report.jobs) != {"running"}:
        out.append(f"the lab runs did not last the test: {', '.join(report.jobs)}")
    if report.during_one_job.p95_ms > LAB_P95_MS:
        out.append(
            f"p95 during a lab run was {report.during_one_job.p95_ms:g} ms,"
            f" over the {LAB_P95_MS:g} ms target"
        )
    if report.people_ratio > PEOPLE_RATIO:
        out.append(
            f"p95 with {PEOPLE} people and {JOBS} jobs was {report.people_ratio:.2f} times"
            f" one person's, over the {PEOPLE_RATIO:g} times target"
        )
    return out


def sign_in(stack: Any, count: int) -> list[str]:
    """``count`` new traders with a book and a live session each, as session
    tokens. Written straight to the state DB of a stack made for the test."""
    from stonks.accounts.portfolios import PortfolioRepository
    from stonks.accounts.scope import Scope
    from stonks.accounts.users import UserRepository
    from stonks.auth.credentials import hash_secret, random_secret
    from stonks.store.state import SqliteState

    now = datetime.now(UTC)
    stamp = now.isoformat(timespec="seconds")
    until = (now + timedelta(hours=4)).isoformat(timespec="seconds")
    tokens = []
    people = [
        stack.add_person("trader", f"load{i}@e2e.test", f"Load {i}").user_id for i in range(count)
    ]
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        for user_id in people:
            state.execute("UPDATE users SET mfa_enrolled_at = ? WHERE id = ?", [stamp, user_id])
            PortfolioRepository(state).create(
                Scope.for_user(UserRepository(state).get(user_id)),
                name="Load book",
                initial_cash=100_000.0,
            )
            token = random_secret()
            csrf = hash_secret(random_secret())
            state.execute(
                "INSERT INTO sessions (id_hash, user_id, csrf_hash, created_at, last_seen_at,"
                " expires_at, mfa_verified_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [hash_secret(token), user_id, csrf, stamp, stamp, until, stamp],
            )
            tokens.append(token)
    return tokens


def _reader(base: str, session: str) -> Callable[[str], None]:
    import urllib.request

    from stonks.api.deps import SESSION_COOKIE

    def fetch(path: str) -> None:
        request = urllib.request.Request(
            base + path, headers={"Cookie": f"{SESSION_COOKIE}={session}"}
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            response.read()

    return fetch


def bench_load_jobs(seconds: float = 20.0, *, workers: bool = False) -> JobsReport:
    """The three rounds on a fresh stack. ``workers`` runs the jobs on lab
    worker processes (``[lab.offload]``) instead of inside the API."""
    from tests.e2e.stack import _server_env, build_stack, start_server, stop_server
    from tools.benchmark import _get, _lab_body, _post, _wait_running, workdir

    token = "bench-" + os.urandom(8).hex()
    processes: list[subprocess.Popen[bytes]] = []
    jobs: list[str] = []
    with workdir() as root:
        stack = build_stack(root / "stack")
        stack.env["STONKS_API_TOKEN"] = token
        if workers:
            stack.env["STONKS_LAB_EXECUTOR"] = "worker"
        sessions = sign_in(stack, PEOPLE)
        start_server(stack)
        base = stack.base_url

        def start_job() -> None:
            if workers:
                command = [sys.executable, "-m", "stonks.lab.offload", "worker"]
                processes.append(
                    subprocess.Popen(
                        command,
                        cwd=stack.root,
                        env=_server_env(stack),
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                )
            job = _post(base, "/api/lab/runs", token, _lab_body(stack))["id"]
            jobs.append(job)
            _wait_running(base, token, job)

        def people(k: int) -> Callable[[str], None]:
            return _reader(base, sessions[k])

        try:
            # First reads fill caches: they are nobody's normal click.
            run_load(base, clients=1, seconds=3, think_seconds=0.0, fetch_for=people)
            one = run_load(base, clients=1, seconds=seconds, fetch_for=people)
            start_job()
            lab = run_load(base, clients=LAB_CLIENTS, seconds=seconds, fetch_for=people)
            start_job()
            many = run_load(
                base,
                clients=PEOPLE,
                seconds=seconds,
                fetch_for=people,
                pace_seconds=1.0,
                pace_jitter=0.5,
            )
            status = tuple(str(_get(base, f"/api/jobs/{j}", token)["status"]) for j in jobs)
            for job in jobs:
                with contextlib.suppress(Exception):
                    _post(base, f"/api/jobs/{job}/cancel", token, {})
        finally:
            for process in processes:
                process.terminate()
            stop_server(stack)
            for process in processes:
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
    return JobsReport(one, lab, many, status)


def main(argv: Sequence[str] | None = None) -> int:
    from stonks.logging import configure_logging

    parser = argparse.ArgumentParser(prog="python -m tools.load_jobs", description=__doc__)
    parser.add_argument("--seconds", type=float, default=20.0, help="seconds per round")
    parser.add_argument("--workers", action="store_true", help="run the jobs on lab workers")
    parser.add_argument("--strict", action="store_true", help="exit 1 on a missed target")
    args = parser.parse_args(argv)
    configure_logging(level="ERROR")
    report = bench_load_jobs(args.seconds, workers=args.workers)
    print(json.dumps({**asdict(report), "people_ratio": round(report.people_ratio, 2)}, indent=2))
    misses = missed(report)
    for miss in misses:
        print(f"WARN  {miss}")
    return 1 if misses and args.strict else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
