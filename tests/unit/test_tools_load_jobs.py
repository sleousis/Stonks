"""Read times beside running lab jobs (REQ-OPS-PERF-3, REQ-API-OPS-7): the
two targets, the sessions the load uses and a steady pace."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from stonks.accounts.users import UserRepository
from stonks.auth.service import AuthService
from stonks.store.state import SqliteState
from tools import load_jobs
from tools.api_load import run_load, summarize


def _report(one=40.0, lab=60.0, many=55.0, *, errors=0, jobs=("running", "running")):
    return load_jobs.JobsReport(
        one_person=summarize([one], 0, 1.0),
        during_one_job=summarize([lab], errors, 1.0),
        during_two_jobs=summarize([many], 0, 1.0),
        jobs=jobs,
    )


def test_a_run_inside_both_targets_misses_nothing():
    assert load_jobs.missed(_report()) == []


@pytest.mark.parametrize(
    ("report", "says"),
    [
        (_report(lab=120.0), "over the 100 ms target"),
        (_report(many=70.0), "1.75 times one person's"),
        (_report(errors=2), "2 requests failed"),
        (_report(jobs=("running", "failed")), "did not last the test"),
    ],
)
def test_each_miss_is_told(report, says):
    [miss] = load_jobs.missed(report)
    assert says in miss


def test_the_command_warns_and_only_fails_when_strict(monkeypatch, capsys):
    monkeypatch.setattr(load_jobs, "bench_load_jobs", lambda s, workers: _report(lab=120.0))
    assert load_jobs.main([]) == 0
    assert "WARN" in capsys.readouterr().out
    assert load_jobs.main(["--strict"]) == 1


def test_the_people_are_really_signed_in(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()

    def add_person(role: str, email: str, name: str) -> SimpleNamespace:
        with SqliteState(tmp_path / "state.sqlite") as state:
            user = UserRepository(state).create(
                display_name=name, role=role, actor="test", email=email
            )
        return SimpleNamespace(user_id=user.id)

    tokens = load_jobs.sign_in(SimpleNamespace(data_dir=tmp_path, add_person=add_person), 2)
    auth = AuthService(lambda: SqliteState(tmp_path / "state.sqlite"))
    people = {auth.principal_for_session(t, unsafe=False).user_id for t in tokens}
    assert len(people) == 2


def test_a_paced_load_spreads_the_clients_and_gives_each_its_own_fetch():
    starts: dict[int, list[float]] = {}
    lock = threading.Lock()

    def fetch_for(k: int):
        def fetch(path: str) -> None:
            with lock:
                starts.setdefault(k, []).append(time.monotonic())

        return fetch

    run_load("http://x", clients=2, seconds=0.5, pace_seconds=0.2, fetch_for=fetch_for)
    assert set(starts) == {0, 1}
    assert starts[1][0] - starts[0][0] == pytest.approx(0.1, abs=0.08)
    assert len(starts[0]) <= 4
