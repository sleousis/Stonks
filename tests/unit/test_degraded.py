"""P49: the health report lists each degraded block with a plain sentence,
and the checks themselves never fail or stall the report."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

import stonks.store.state as state_mod
from stonks.app.degraded import LAB_JOB_KINDS, DegradedService
from stonks.app.jobs import Job, StalledJob
from stonks.app.last_known import Reading
from stonks.assistant.fake import FakeChatModel
from stonks.config import Settings

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


class _Backfill:
    def __init__(self, reading: Reading[Any], failure: str | None = None) -> None:
        self.reading = reading
        self._failure = failure

    def status_reading(self) -> Reading[Any]:
        return self.reading

    def failure(self) -> str | None:
        return self._failure


class _Jobs:
    def __init__(self, stalled: list[StalledJob] | None = None, error: str | None = None):
        self._stalled = stalled or []
        self._error = error
        self.calls: list[tuple[list[str], datetime]] = []
        self.streak = 0

    def crash_streak(self, kinds: Any, *, since: datetime) -> int:
        return self.streak

    def stalled(self, kinds: Any, *, since: datetime) -> list[StalledJob]:
        self.calls.append((sorted(kinds), since))
        if self._error:
            raise RuntimeError(self._error)
        return self._stalled


class _Assistant:
    def __init__(self, settings: Settings, model: FakeChatModel) -> None:
        self._settings = settings
        self.model = model
        self.built = 0

    @property
    def config(self) -> Any:
        return self._settings.assistant

    def model_factory(self, config: Any) -> FakeChatModel:
        self.built += 1
        return self.model


def _idle() -> Reading[Any]:
    return Reading(value=object(), age_seconds=3.0, refreshing=False)


class _State:
    """A state connection holding only the given delivery rows."""

    def __init__(self, deliveries: list[dict[str, Any]]) -> None:
        self._rows = deliveries

    def sql(self, _query: str, params: list[Any]) -> list[dict[str, Any]]:
        return [r for r in self._rows if r["channel"] == params[0]]


def _context(
    settings: Settings,
    deliveries: list[dict[str, Any]] | None = None,
    lake_problem: str | None = None,
) -> SimpleNamespace:
    @contextmanager
    def state() -> Iterator[_State]:
        yield _State(deliveries or [])

    return SimpleNamespace(
        settings=settings, base_settings=settings, state=state, lake_problem=lake_problem
    )


def _service(
    *,
    backfill: Reading[Any] | None = None,
    backfill_failure: str | None = None,
    deliveries: list[dict[str, Any]] | None = None,
    jobs: _Jobs | None = None,
    model: FakeChatModel | None = None,
    base_url: str | None = None,
    lake_problem: str | None = None,
) -> tuple[DegradedService, _Assistant]:
    settings = Settings()
    settings.assistant.base_url = base_url
    assistant = _Assistant(settings, model or FakeChatModel())
    service = DegradedService(
        _context(settings, deliveries, lake_problem),  # type: ignore[arg-type]
        jobs=jobs or _Jobs(),
        backfill=_Backfill(backfill or _idle(), backfill_failure),
        assistant=assistant,
        clock=lambda: NOW,
    )
    return service, assistant


@pytest.fixture(autouse=True)
def _no_slow_queries():
    state_mod.SLOW_QUERIES.clear()
    yield
    state_mod.SLOW_QUERIES.clear()


def test_nothing_degraded_lists_nothing():
    service, _ = _service()
    assert service.blocks() == []


def test_a_backfill_status_refreshing_past_its_wait_says_how_old_the_counts_are():
    reading = Reading(value=object(), age_seconds=312.0, refreshing=True, running_seconds=74.0)
    service, _ = _service(backfill=reading)
    [block] = service.blocks()
    assert block.block == "backfill_status"
    assert block.age_seconds == 312.0
    assert block.message == (
        "The backfill status is slow to refresh: a read has run for 1 min, "
        "so the counts shown are 5 min old."
    )


def test_a_backfill_status_with_no_counts_yet():
    reading = Reading(value=None, age_seconds=None, refreshing=True, running_seconds=40.0)
    service, _ = _service(backfill=reading)
    [block] = service.blocks()
    assert block.message == (
        "The backfill status is slow to refresh: a read has run for 40 s "
        "and no counts have been read yet."
    )


def test_a_failed_backfill_refresh_is_stale():
    reading = Reading(value=object(), age_seconds=7200.0, refreshing=False, error="disk I/O error")
    service, _ = _service(backfill=reading)
    [block] = service.blocks()
    assert block.block == "backfill_status"
    assert block.message == (
        "The backfill status could not be refreshed (disk I/O error), "
        "so the counts shown are 2 h old."
    )


def test_slow_state_queries_in_the_window_are_counted():
    service, _ = _service()
    state_mod.SLOW_QUERIES.record("SELECT a", 1.4, "t1")
    state_mod.SLOW_QUERIES.record("SELECT b", 76.2, "t2")
    [block] = service.blocks()
    assert block.block == "state_queries"
    assert block.message == (
        "2 state database queries took longer than 1 s in the last 15 minutes "
        "(the slowest took 76.2 s)."
    )
    assert block.age_seconds is not None and block.age_seconds < 60


def test_slow_queries_outside_the_window_are_not_listed(monkeypatch):
    service, _ = _service()
    state_mod.SLOW_QUERIES.record("SELECT a", 2.0, "t1")
    later = time.time() + 16 * 60
    monkeypatch.setattr(state_mod.time, "time", lambda: later)
    assert service.blocks() == []


def test_an_offline_assistant_model_is_listed():
    service, _ = _service(
        base_url="http://127.0.0.1:11434/v1",
        model=FakeChatModel(offline="model endpoint not reachable at http://127.0.0.1:11434/v1"),
    )
    [block] = service.blocks()
    assert block.block == "assistant_model"
    assert block.message == (
        "The assistant model is offline (model endpoint not reachable at "
        "http://127.0.0.1:11434/v1). The assistant cannot answer until it is back."
    )


def test_the_assistant_is_pinged_at_most_once_a_minute():
    service, assistant = _service(base_url="http://127.0.0.1:11434/v1")
    assert service.blocks() == []
    assert service.blocks() == []
    assert assistant.built == 1


def test_an_assistant_that_is_off_is_not_degraded():
    service, assistant = _service(model=FakeChatModel(offline="down"))
    assert service.blocks() == []
    assert assistant.built == 0


def test_a_lab_job_with_no_progress_is_listed():
    job = Job(
        id="job-1",
        kind="lab_run",
        params={},
        status="running",
        progress=0.4,
        message="trial 4 of 10",
        created_at=NOW - timedelta(hours=3),
        started_at=NOW - timedelta(hours=3),
    )
    jobs = _Jobs([StalledJob(job, NOW - timedelta(minutes=95))])
    service, _ = _service(jobs=jobs)
    [block] = service.blocks()
    assert block.block == "lab_job"
    assert block.subject == "job-1"
    assert block.age_seconds == 95 * 60
    assert block.message == (
        "The lab run job job-1 has made no progress for 1.6 h (40% done, last step: trial 4 of 10)."
    )
    kinds, since = jobs.calls[0]
    assert set(kinds) == LAB_JOB_KINDS
    assert since == NOW - timedelta(minutes=30)


def test_a_failing_check_is_itself_listed_and_never_raises():
    service, _ = _service(jobs=_Jobs(error="database is locked"))
    [block] = service.blocks()
    assert block.block == "lab_job"
    assert block.message == "The lab jobs could not be checked (database is locked)."


def test_a_slow_check_is_bounded():
    release = threading.Event()

    class _SlowJobs(_Jobs):
        def stalled(self, kinds: Any, *, since: datetime) -> list[StalledJob]:
            release.wait(10)
            return []

    service, _ = _service(jobs=_SlowJobs())
    started = time.monotonic()
    try:
        assert service.blocks() == []
    finally:
        release.set()
    assert time.monotonic() - started < 5.0


def test_cached_only_reads_and_pings_nothing():
    jobs = _Jobs()
    service, assistant = _service(jobs=jobs, base_url="http://127.0.0.1:11434/v1")
    assert service.blocks(fresh=False) == []
    assert jobs.calls == [] and assistant.built == 0


def test_cached_only_serves_the_last_results():
    service, _ = _service(
        jobs=_Jobs(error="database is locked"),
        base_url="http://127.0.0.1:11434/v1",
        model=FakeChatModel(offline="refused"),
    )
    fresh = service.blocks()
    assert [b.block for b in fresh] == ["assistant_model", "lab_job"]
    assert service.blocks(fresh=False) == fresh


def test_cached_only_never_reads_the_console_overrides():
    """The public probe must answer at once: the effective settings re-read
    the overrides from the state file, so it uses the last ones seen."""
    base = Settings()

    class _Context:
        base_settings = base
        reads = 0

        @property
        def settings(self) -> Settings:
            type(self).reads += 1
            return base

        state = staticmethod(_context(base).state)

    service = DegradedService(
        _Context(),  # type: ignore[arg-type]
        jobs=_Jobs(),
        backfill=_Backfill(_idle()),
        assistant=_Assistant(base, FakeChatModel()),
        clock=lambda: NOW,
    )
    assert service.blocks(fresh=False) == []
    assert _Context.reads == 0
    service.blocks()
    seen = _Context.reads
    assert seen >= 1
    service.blocks(fresh=False)
    assert _Context.reads == seen


# ---- review fixes: no failure is swallowed (P49) --------------------------------


def test_a_backfill_status_that_could_not_be_read_at_all_is_listed():
    reading = Reading(value=None, age_seconds=None, refreshing=False, error="database is locked")
    service, _ = _service(backfill=reading)
    [block] = service.blocks()
    assert block.block == "backfill_status"
    assert block.message == "The backfill status could not be read (database is locked)."


class _CrashingModel(FakeChatModel):
    async def ping(self) -> None:
        raise RuntimeError("bad base url")


def test_an_assistant_ping_that_fails_unexpectedly_is_listed_as_offline():
    service, _ = _service(base_url="http://127.0.0.1:11434/v1", model=_CrashingModel())
    [block] = service.blocks()
    assert block.block == "assistant_model"
    assert "RuntimeError: bad base url" in block.message


def test_assistant_reachable_shares_the_ping_and_says_up_or_down():
    service, assistant = _service(base_url="http://127.0.0.1:11434/v1")
    assert service.assistant_reachable() is True
    assert service.blocks() == []
    assert assistant.built == 1  # one shared ping
    down, _ = _service(base_url="http://127.0.0.1:11434/v1", model=FakeChatModel(offline="x"))
    assert down.assistant_reachable() is False


def test_assistant_reachable_is_none_while_the_assistant_is_off():
    service, assistant = _service()
    assert service.assistant_reachable() is None
    assert assistant.built == 0


# ---- a broken block is named (REQ-QUAL-RES-8) -----------------------------------


def test_a_backfill_that_stopped_with_an_error_is_named():
    service, _ = _service(backfill_failure="The disk is full.")
    [block] = service.blocks()
    assert block.block == "backfill"
    assert block.message == "The backfill stopped. The disk is full. What it stored is kept."


@pytest.mark.parametrize(("streak", "named"), [(2, False), (3, True)])
def test_a_lab_whose_jobs_keep_crashing_is_named(streak, named):
    jobs = _Jobs()
    jobs.streak = streak
    service, _ = _service(jobs=jobs)
    assert [b.block for b in service.blocks()] == (["lab"] if named else [])


def _delivery(channel: str, status: str) -> dict[str, Any]:
    at = (NOW - timedelta(minutes=5)).isoformat()
    return {
        "channel": channel,
        "status": status,
        "deferred": 0,
        "created_at": at,
        "updated_at": at,
    }


def test_a_channel_whose_messages_all_fail_is_named():
    service, _ = _service(deliveries=[_delivery("telegram", "dead"), _delivery("email", "sent")])
    [block] = service.blocks()
    assert (block.block, block.subject) == ("notifications", "telegram")
    assert block.message == "Telegram messages: Every recent delivery failed."


def test_a_dead_stream_is_named_only_while_streaming_is_on(tmp_path):
    from stonks.engine.status import EngineStatusStore

    path = tmp_path / "state.sqlite"
    with state_mod.SqliteState(path) as state:
        state.migrate()
    EngineStatusStore(path).start("eng-1", calendar="XNYS", now=NOW - timedelta(minutes=20))
    service, assistant = _service()
    settings = assistant._settings
    settings.state.path = path
    settings.streaming.enabled = False
    assert service.blocks() == []
    settings.streaming.enabled = True
    [block] = service.blocks()
    assert (block.block, block.subject) == ("streaming", "eng-1")
    assert block.message.startswith("The live engine has not reported for 20 min.")


def test_a_lake_that_does_not_open_is_listed_first():
    """REQ-DATA-STORE-14: the app serves without its lake and says so."""
    service, *_ = _service(lake_problem="the lake file lake.duckdb cannot be opened: it is damaged")
    for fresh in (True, False):
        block = service.blocks(fresh=fresh)[0]
        assert block.block == "lake"
        assert block.message == (
            "The lake file lake.duckdb cannot be opened: it is damaged. "
            "Pages that read market data stay empty until it opens."
        )
