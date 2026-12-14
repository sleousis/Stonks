"""The written load target for open sign-up, and the test that proves it
(REQ-OPS-PERF-11, docs/capacity.md "Load target").

    uv run python -m tools.load_target                 # the target, on a seeded stack
    uv run python -m tools.load_target --people 40 --rps 80   # find the ceiling
    uv run python -m tools.load_target --strict        # exit 1 on a missed budget

It builds the seeded e2e install in a temp folder, adds :data:`TARGET`
``people`` with real (full cost) password hashes and a second factor each,
and starts ``stonks serve``:

1. **Sign-in.** Everyone signs in at the same moment, password and code.
2. **Today.** Everyone stays signed in and keeps opening Today, paced so all
   of them together send ``requests_per_second``.
3. **The tick.** A real trading run starts while that load goes on.

A missed budget warns (owner decision QUAL11). Nothing touches the network.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import http.cookiejar
import json
import sys
import threading
import time
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from typing import Any

from tools.api_load import LoadResult, percentile, run_load

#: What the console reads to draw Today (web/src/app/pages/home/home-store.ts).
TODAY_PATHS: tuple[str, ...] = (
    "/api/auth/me",
    "/api/portfolios",
    "/api/portfolio",
    "/api/pnl",
    "/api/orders?limit=50",
    "/api/orders/fills?limit=50",
    "/api/subscriptions",
    "/api/shadow/pnl",
    "/api/tickets?status=awaiting_approval",
    "/api/ticks?limit=20",
    "/api/onboarding",
    "/api/market/breadth",
)


@dataclass(frozen=True)
class LoadTarget:
    """How many people at once the home PC serves, and how fast."""

    #: People signed in and using the console at the same time.
    people: int = 20
    #: Requests a second from all of them together.
    requests_per_second: float = 40.0
    #: Password and second factor together, everyone at the same moment.
    sign_in_p95_ms: float = 2000.0
    #: One read of Today (REQ-QUAL-PERF-1).
    today_p95_ms: float = 150.0
    today_p99_ms: float = 500.0
    #: A trading run under that load (REQ-OPS-PERF-2).
    tick_seconds: float = 5.0


TARGET = LoadTarget()


@dataclass(frozen=True)
class LoadReport:
    target: LoadTarget
    sign_in_p50_ms: float
    sign_in_p95_ms: float
    today: LoadResult
    today_during_tick: LoadResult
    tick_seconds: float
    tick_status: str


def missed(report: LoadReport) -> list[str]:
    """Every budget the run did not keep, in plain words."""
    t = report.target
    out = []

    def over(what: str, got: float, budget: float, unit: str) -> None:
        if got > budget:
            out.append(f"{what} took {got:g} {unit}, over the {budget:g} {unit} budget")

    over("sign-in (p95)", report.sign_in_p95_ms, t.sign_in_p95_ms, "ms")
    for name, load in (("Today", report.today), ("Today during a tick", report.today_during_tick)):
        over(f"{name} (p95)", load.p95_ms, t.today_p95_ms, "ms")
        over(f"{name} (p99)", load.p99_ms, t.today_p99_ms, "ms")
        if load.errors:
            out.append(f"{name}: {load.errors} of {load.requests} requests failed")
        # Too slow to keep the pace is a miss too, even with no slow request.
        if load.requests_per_second < 0.9 * t.requests_per_second:
            out.append(
                f"{name}: {load.requests_per_second:g} requests a second,"
                f" under the {t.requests_per_second:g} target"
            )
    if report.tick_status != "succeeded":
        out.append(f"the tick ended {report.tick_status}")
    over("the tick", report.tick_seconds, t.tick_seconds, "s")
    return out


# ---- people -----------------------------------------------------------------------------


def add_people(stack: Any, n: int) -> list[Any]:
    """``n`` traders with a portfolio each, a production-cost password hash
    (the e2e stack's own people use a cheap one) and a second factor."""
    import pyotp

    from stonks.accounts.portfolios import PortfolioRepository
    from stonks.accounts.scope import Scope
    from stonks.accounts.users import UserRepository
    from stonks.auth.passwords import PasswordHasher
    from stonks.security.crypto import SecretBox
    from stonks.store.state import SqliteState
    from tests.e2e.stack import PASSWORD, _seal_totp

    hashed = PasswordHasher().hash(PASSWORD)
    box = SecretBox.from_env(stack.env)
    now = datetime.now(UTC).isoformat()
    people = []
    for i in range(n):
        person = stack.add_person("trader", f"load{i:03d}@e2e.test", f"Load {i}")
        person.totp_secret = pyotp.random_base32()
        people.append(person)
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        users = UserRepository(state)
        for i, person in enumerate(people):
            state.execute(
                "UPDATE users SET password_hash = ?, totp_secret_enc = ?, mfa_enrolled_at = ?"
                " WHERE id = ?",
                [hashed, _seal_totp(box, person.user_id, person.totp_secret), now, person.user_id],
            )
            PortfolioRepository(state).create(
                Scope.for_user(users.get(person.user_id)), name=f"Load book {i}", initial_cash=1e4
            )
    return people


class Browser:
    """One person's cookies, like one tab of the console."""

    def __init__(self, base_url: str) -> None:
        self._base = base_url
        self._csrf = ""
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            urllib.request.ProxyHandler({}),
        )

    def get(self, path: str) -> None:
        with self._opener.open(self._base + path, timeout=30) as resp:
            resp.read()

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(
            self._base + path,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "X-CSRF-Token": self._csrf},
            method="POST",
        )
        with self._opener.open(request, timeout=30) as resp:
            return json.loads(resp.read())

    def sign_in(self, person: Any) -> float:
        """Milliseconds for the password and the second factor."""
        code = person.code()
        started = time.perf_counter()
        login = self._post("/api/auth/login", {"email": person.email, "password": person.password})
        self._csrf = login["csrf_token"]
        verified = self._post("/api/auth/mfa/verify", {"code": code})
        took = (time.perf_counter() - started) * 1000.0
        self._csrf = verified["csrf_token"] or self._csrf
        return took


# ---- the run -----------------------------------------------------------------------------


def _load(browsers: Sequence[Browser], target: LoadTarget, seconds: float) -> LoadResult:
    return run_load(
        "",
        clients=len(browsers),
        seconds=seconds,
        paths=TODAY_PATHS,
        fetch_for=lambda k: browsers[k].get,
        pace_seconds=len(browsers) / target.requests_per_second,
    )


def _tick(base_url: str, token: str, as_of: str) -> tuple[float, str]:
    from tools.benchmark import _get, _post

    started = time.perf_counter()
    job = _post(base_url, "/api/ticks", token, {"as_of": as_of})
    deadline = time.monotonic() + 120
    status = job["status"]
    while status in ("queued", "running") and time.monotonic() < deadline:
        time.sleep(0.05)
        status = _get(base_url, f"/api/jobs/{job['id']}", token)["status"]
    return time.perf_counter() - started, status


def during[T](work: Callable[[], T], load: Callable[[], LoadResult]) -> tuple[T, LoadResult]:
    """``work`` started a second into ``load``."""
    out: list[LoadResult] = []
    thread = threading.Thread(target=lambda: out.append(load()), daemon=True)
    thread.start()
    time.sleep(1.0)
    result = work()
    thread.join()
    return result, out[0]


def bench_load(target: LoadTarget = TARGET, *, seconds: float = 15.0) -> LoadReport:
    """The three steps of the module doc, on a fresh seeded stack."""
    import os

    from tests.e2e.stack import build_stack, start_server, stop_server
    from tools.benchmark import workdir

    token = "bench-" + os.urandom(8).hex()
    with workdir() as root:
        stack = build_stack(root / "stack")
        stack.env["STONKS_API_TOKEN"] = token
        people = add_people(stack, target.people)
        start_server(stack)
        try:
            browsers = [Browser(stack.base_url) for _ in people]
            with concurrent.futures.ThreadPoolExecutor(len(people)) as pool:
                sign_ins = list(pool.map(Browser.sign_in, browsers, people))
            for path in TODAY_PATHS:  # the app's own first reads are not the load
                browsers[0].get(path)
            today = _load(browsers, target, seconds)
            as_of = stack.next_tick_date().isoformat()
            (tick_seconds, status), busy = during(
                lambda: _tick(stack.base_url, token, as_of),
                lambda: _load(browsers, target, seconds),
            )
        finally:
            stop_server(stack)
    return LoadReport(
        target=target,
        sign_in_p50_ms=round(percentile(sign_ins, 0.5), 1),
        sign_in_p95_ms=round(percentile(sign_ins, 0.95), 1),
        today=today,
        today_during_tick=busy,
        tick_seconds=round(tick_seconds, 2),
        tick_status=status,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.load_target", description=__doc__)
    parser.add_argument("--people", type=int, default=TARGET.people)
    parser.add_argument("--rps", type=float, default=TARGET.requests_per_second)
    parser.add_argument("--seconds", type=float, default=15.0, help="seconds per load round")
    parser.add_argument("--strict", action="store_true", help="exit 1 on a missed budget")
    args = parser.parse_args(argv)
    target = replace(TARGET, people=args.people, requests_per_second=args.rps)
    report = bench_load(target, seconds=args.seconds)
    print(json.dumps(asdict(report), indent=2))
    misses = missed(report)
    for miss in misses:
        print(f"WARN  {miss}")
    if not misses:
        print(f"OK    {target.people} people at {target.requests_per_second:g} requests a second")
    return 1 if misses and args.strict else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
