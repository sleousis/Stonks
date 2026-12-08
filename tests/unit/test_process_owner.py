"""Owner strings carry the process's start identity, so a reused pid (a
container restarted with a fixed hostname, or a reboot) never looks like
the process that opened a running row."""

from __future__ import annotations

import os
import socket
import subprocess
import sys

from stonks import processes
from stonks.processes import owner_alive, parse_owner, process_start_token, this_owner


def test_this_owner_names_host_pid_and_start() -> None:
    owner = this_owner()
    host_pid, sep, start = owner.partition("@")
    assert sep == "@" and start
    assert host_pid == f"{socket.gethostname()}:{os.getpid()}"
    assert start == process_start_token(os.getpid())


def test_start_token_is_stable_for_one_process() -> None:
    assert process_start_token(os.getpid()) == process_start_token(os.getpid())


def test_start_token_of_a_missing_process_is_none() -> None:
    assert process_start_token(0) is None
    assert process_start_token(2**22 + 12345) is None


def test_parse_owner_reads_old_and_new_spellings() -> None:
    assert parse_owner("pc:42") == ("pc", 42)
    assert parse_owner("pc:42@b1.123") == ("pc", 42)
    assert parse_owner("stonks-api:7@abc") == ("stonks-api", 7)
    assert parse_owner("pc") is None
    assert parse_owner("pc:x@y") is None
    assert parse_owner(None) is None


def test_owner_alive_for_this_process() -> None:
    assert owner_alive(this_owner())


def test_reused_pid_with_another_start_is_dead(monkeypatch) -> None:
    pid = os.getpid()
    owner = f"{socket.gethostname()}:{pid}@not-this-start"
    assert not owner_alive(owner)


def test_old_owner_without_start_falls_back_to_the_pid() -> None:
    assert owner_alive(f"{socket.gethostname()}:{os.getpid()}")


def test_unknown_start_on_this_system_trusts_the_pid(monkeypatch) -> None:
    monkeypatch.setattr(processes, "process_start_token", lambda _pid: None)
    assert owner_alive(f"{socket.gethostname()}:{os.getpid()}@whatever")


def test_finished_child_is_dead() -> None:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    token = process_start_token(child.pid)
    child.wait()
    owner = f"{socket.gethostname()}:{child.pid}@{token or 'x'}"
    assert not owner_alive(owner)


def test_other_host_is_not_judged_here() -> None:
    assert owner_alive("some-other-host:1@x") is None


def test_tick_owner_records_the_start_and_a_restart_reads_as_gone() -> None:
    import json
    from datetime import UTC, datetime

    from stonks.production import tick as tick_mod

    owner = tick_mod.tick_owner()
    assert owner["start"] == process_start_token(os.getpid())
    now = datetime(2026, 12, 7, tzinfo=UTC)
    stale = dict(owner, start="an-earlier-process")
    tick_mod._RUNNING.add("t1")
    try:
        mine = json.dumps({tick_mod.OWNER_KEY: owner})
        old = json.dumps({tick_mod.OWNER_KEY: stale})
        assert not tick_mod._owner_gone("t1", mine, now.isoformat(), now)
        assert tick_mod._owner_gone("t1", old, now.isoformat(), now)
    finally:
        tick_mod._RUNNING.discard("t1")


def test_ingest_run_of_a_restarted_process_is_gone(tmp_path) -> None:
    from datetime import UTC, datetime

    from stonks.store.ingest_runs import mark_done, mark_live, owner_gone

    now = datetime(2026, 12, 7, tzinfo=UTC)
    lake = tmp_path / "lake.duckdb"
    mark_live(lake, 5)
    try:
        assert not owner_gone(lake, 5, this_owner(), now, now)
        stale = this_owner().partition("@")[0] + "@an-earlier-process"
        assert owner_gone(lake, 5, stale, now, now)
    finally:
        mark_done(lake, 5)
