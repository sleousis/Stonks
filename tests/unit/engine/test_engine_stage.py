"""What the engine is doing, in one word and one sentence (REQ-ADV-IMON-10,
REQ-ADV-XC-11): turned off, not started, starting, live, stale, crashed,
market closed or stopped."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.app.stream import engine_note, engine_stage, engine_view, overall_stage
from stonks.engine.status import EngineStatus
from stonks.scheduling.calendar import get_calendar
from stonks.streaming.health import StreamHealth

NOW = datetime(2026, 9, 28, 15, 0, tzinfo=UTC)
STALE = timedelta(seconds=120)


def status(**over) -> EngineStatus:
    health = StreamHealth(source="replay", state=over.pop("stream", "streaming"))
    values = {
        "engine_id": "default",
        "calendar": "24/7",
        "state": "streaming",
        "started_at": NOW - timedelta(hours=1),
        "updated_at": NOW - timedelta(seconds=5),
        "stopped_at": None,
        "last_dispatch_at": NOW - timedelta(seconds=20),
        "snapshot": {"stream": health.snapshot(), "books": over.pop("books", [])},
    }
    return EngineStatus(**{**values, **over})


def stage(s: EngineStatus, *, market_open=True, process_up=True, last_run="running") -> str:
    return engine_stage(
        s, NOW, stale_after=STALE, market_open=market_open,
        process_up=lambda: process_up, last_run=last_run,
    )  # fmt: skip


def test_each_state_of_a_reported_engine():
    assert stage(status()) == "live"
    assert stage(status(), market_open=False) == "closed"
    assert stage(status(last_dispatch_at=None, stream="connecting")) == "starting"
    assert stage(status(last_dispatch_at=None)) == "starting"
    # connected and waiting for the open is market closed, not starting
    assert stage(status(last_dispatch_at=None), market_open=False) == "closed"
    stopped = status(stopped_at=NOW)
    assert stage(stopped, last_run="stopped") == "stopped"
    assert stage(stopped, last_run="failed") == "crashed"


def test_an_engine_that_stopped_reporting_is_stale_or_crashed():
    quiet = status(updated_at=NOW - timedelta(minutes=10))
    assert stage(quiet, process_up=True) == "stale"
    assert stage(quiet, process_up=False) == "crashed"


def test_the_lock_is_probed_only_for_a_quiet_engine():
    def never() -> bool:
        raise AssertionError("a healthy engine's lock is left alone")

    assert engine_stage(
        status(), NOW, stale_after=STALE, market_open=True, process_up=never, last_run="running"
    ) == "live"  # fmt: skip


@pytest.mark.parametrize(
    ("enabled", "stages", "want"),
    [
        (False, [], "off"),
        (False, ["stopped"], "off"),
        (False, ["crashed"], "off"),
        (False, ["live"], "live"),  # turned off while it runs: it still trades
        (True, [], "not_started"),
        (True, ["stopped"], "not_started"),
        (True, ["crashed"], "crashed"),
        (True, ["stale"], "stale"),
        (True, ["closed"], "closed"),
        (True, ["live", "crashed"], "crashed"),
    ],
)
def test_the_whole_engine_in_one_state(enabled, stages, want):
    assert overall_stage(enabled, stages) == want


def test_the_note_says_what_to_do():
    assert "turned off" in engine_note("off", books=0)
    assert "System settings" in engine_note("off", books=0)
    assert "Set one up on the page of a paper portfolio" in engine_note("not_started", books=0)
    assert "15 minutes before" in engine_note("not_started", books=1)
    assert engine_note("not_started", books=1, problem="Raise the account.") == (
        "The engine will not start. Raise the account."
    )
    for state in ("starting", "live", "stale", "crashed", "closed", "stopped"):
        assert engine_note(state, books=1).endswith(".")


def test_a_paper_engine_that_reports_is_not_real_money():
    """``live`` means running and reporting. Real money is its own field."""
    paper = status(books=[{"id": "b", "portfolio_id": "pf", "simulated": True}])
    broker = status(books=[{"id": "b", "portfolio_id": "pf", "simulated": False}])
    kw = {
        "deadman_minutes": 5,
        "stale_after": STALE,
        "calendar_for": get_calendar,
    }
    view = engine_view(paper, NOW, real_money={"pf"}, **kw)
    assert (view.live, view.real_money, view.stage) == (True, False, "live")
    assert engine_view(broker, NOW, real_money={"pf"}, **kw).real_money is True
    assert engine_view(broker, NOW, **kw).real_money is False
