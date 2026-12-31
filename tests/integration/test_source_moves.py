"""A ticker moves to another price source for good only when its last 60
shared sessions agree, or an admin says so (REQ-DATA-LOSS-6)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.ingest import wiring
from stonks.ingest.backfill.service import make_pipeline_factory
from stonks.ingest.quality_config import DataQualityConfig
from stonks.ingest.source_moves import (
    LIMIT,
    SESSIONS,
    MoveError,
    compare,
    compare_with_source,
    decide_move,
    moved_tickers,
    open_move,
    record_move,
)
from stonks.ingest.sources.base import DataSourceError
from stonks.ingest.sources.registry import SourceConfigError
from tests.fixtures.universes import bars, seed_daily_bars

NOW = datetime(2026, 10, 14, 23, 0, tzinfo=UTC)
TODAY = NOW.date()


def _days(n: int) -> list[date]:
    return [d.date() for d in pd.bdate_range(end=TODAY, periods=n)]


def _flat(n: int, close: float = 100.0) -> dict[date, tuple[float, float | None]]:
    return dict.fromkeys(_days(n), (close, close))


class _Source:
    def __init__(self, source_id: str, close: float = 10.0) -> None:
        self.source_id = source_id
        self.close = close
        self.asked: list[tuple[str, date | None, date | None]] = []
        self.fails = False

    def fetch_prices(self, ticker, since=None, until=None):
        self.asked.append((ticker, since, until))
        if self.fails:
            raise DataSourceError("down")
        return bars(ticker, since or date(2026, 1, 1), until or TODAY, self.close)


# ---- the comparison ------------------------------------------------------------------------


def test_sixty_equal_sessions_agree():
    found = compare(_flat(80), _flat(80))
    assert found.agrees and found.sessions == SESSIONS and found.differing == 0


def test_one_close_over_the_limit_does_not_agree_and_is_named():
    other = _flat(80)
    day = _days(80)[-10]
    other[day] = (100.51, 100.51)
    found = compare(_flat(80), other)
    assert not found.agrees and found.differing == 1 and found.worst_day == day
    assert "1 of 60" in found.detail and "0.51%" in found.detail
    other[day] = (100 * (1 + LIMIT) - 0.01, 100 * (1 + LIMIT) - 0.01)
    assert compare(_flat(80), other).agrees


def test_a_difference_older_than_the_last_sixty_sessions_does_not_count():
    other = _flat(80)
    other[_days(80)[0]] = (50.0, 50.0)
    assert compare(_flat(80), other).agrees


def test_adjusted_closes_are_compared_so_a_split_is_no_difference():
    """One source quotes the day as traded, the other after the split."""
    stored = dict.fromkeys(_days(60), (200.0, 100.0))
    other = dict.fromkeys(_days(60), (100.0, 100.0))
    assert compare(stored, other).agrees


def test_too_few_shared_sessions_never_agree():
    found = compare(_flat(80), _flat(59))
    assert not found.agrees and "59 sessions of the 60" in found.detail
    none = compare(_flat(5), {})
    assert not none.agrees and "share no session" in none.detail


def test_a_ticker_with_nothing_stored_cannot_be_compared(lake):
    with pytest.raises(MoveError, match="no stored daily price"):
        compare_with_source(lake, _Source("yahoo"), "NONE.US", TODAY)


def test_the_window_holds_sixty_sessions(lake):
    seed_daily_bars(lake, "AAA.US", date(2026, 1, 1), TODAY)
    found = compare_with_source(lake, _Source("yahoo"), "AAA.US", TODAY)
    assert found.agrees


# ---- the record ----------------------------------------------------------------------------


def _record(state, ticker="AAA.US", *, agrees=True):
    found = compare(_flat(60), _flat(60) if agrees else _flat(60, 110.0))
    return record_move(
        state, ticker, "eodhd", "yahoo", found, actor="user:1", reason="plan ends", now=NOW
    )


def test_a_move_that_agrees_starts_and_one_that_differs_waits(state, tmp_path):
    path = tmp_path / "state.sqlite"
    assert _record(state).status == "active"
    held = _record(state, "BBB.US", agrees=False)
    assert held.status == "held" and held.differing == 60
    assert moved_tickers(path, "eodhd") == {"AAA.US": "yahoo"}
    assert moved_tickers(path, "yahoo") == {}
    done = decide_move(state, held.id, "approve", actor="user:2", reason="fine", now=NOW)
    assert done.status == "active" and done.decided_by == "user:2"
    assert set(moved_tickers(path, "eodhd")) == {"AAA.US", "BBB.US"}


def test_only_the_right_step_is_taken_and_one_move_is_open(state):
    move = _record(state)
    with pytest.raises(MoveError, match="open move"):
        _record(state)
    with pytest.raises(MoveError, match="is active"):
        decide_move(state, move.id, "approve", actor="a", reason="r", now=NOW)
    assert decide_move(state, move.id, "end", actor="a", reason="r", now=NOW).status == "ended"
    assert open_move(state, "AAA.US") is None
    held = _record(state, agrees=False)
    refused = decide_move(state, held.id, "refuse", actor="a", reason="r", now=NOW)
    assert refused.status == "refused"


def test_an_install_without_a_state_database_has_no_moves(tmp_path):
    assert moved_tickers(tmp_path / "none.sqlite", "eodhd") == {}
    assert not (tmp_path / "none.sqlite").exists()


# ---- what the ingest does with it ----------------------------------------------------------


def _pipeline(settings, primary, lake, other):
    def build(source_id, cfg):
        if isinstance(other, Exception):
            raise other
        assert source_id == "yahoo"
        return other

    return wiring.build_ingest_pipeline(
        settings,
        primary,
        lake,
        notifier=SimpleNamespace(send=lambda *a, **k: None),
        source_factory=build,
    )


@pytest.fixture
def settings(tmp_path):
    from stonks.config import Settings

    s = Settings()
    s.state.path = tmp_path / "state.sqlite"
    s.lake.path = tmp_path / "lake.duckdb"
    return s


def test_the_new_source_serves_the_ticker_and_the_old_one_the_rest(lake, state, settings):
    _record(state)
    old, new = _Source("eodhd"), _Source("yahoo", close=10.0)
    since = TODAY - timedelta(days=12)
    result = _pipeline(settings, old, lake, new).run_prices(
        ["AAA.US", "BBB.US"], since=since, until=TODAY - timedelta(days=5)
    )
    assert result.tickers_ok == 2
    assert [t for t, *_ in old.asked] == ["BBB.US"]
    assert new.asked == [("AAA.US", since, TODAY - timedelta(days=5))]
    writes = lake.bar_writes(["AAA.US", "BBB.US"])
    assert dict(zip(writes["ticker"], writes["source"], strict=True)) == {
        "AAA.US": "yahoo",
        "BBB.US": "eodhd",
    }
    # a move is no outage: the run does not report a fallback in use
    assert not (result.quality or {}).get("supplied_by")


@pytest.mark.parametrize("why", ["down", "not set up"])
def test_a_moved_ticker_fails_rather_than_falling_back_to_the_old_source(
    lake, state, settings, why
):
    _record(state)
    old, new = _Source("eodhd"), _Source("yahoo")
    new.fails = True
    other = new if why == "down" else SourceConfigError("no key")
    result = _pipeline(settings, old, lake, other).run_prices(["AAA.US"], until=TODAY)
    assert result.tickers_failed == 1 and old.asked == []


def test_an_ended_move_goes_back_to_the_old_source(lake, state, settings):
    move = _record(state)
    decide_move(state, move.id, "end", actor="a", reason="r", now=NOW)
    old, new = _Source("eodhd"), _Source("yahoo")
    _pipeline(settings, old, lake, new).run_prices(["AAA.US"], until=TODAY - timedelta(days=5))
    assert len(old.asked) == 1 and new.asked == []


def test_the_backfill_leaves_a_moved_ticker_alone(lake, state, tmp_path):
    _record(state)
    make = make_pipeline_factory(
        lake, DataQualityConfig(), 5e-4, clock=lambda: NOW, state_path=tmp_path / "state.sqlite"
    )
    vendor = _Source("eodhd")
    result = make(vendor).run_prices(["AAA.US", "BBB.US"], until=TODAY - timedelta(days=5))
    assert [t for t, *_ in vendor.asked] == ["BBB.US"]
    assert result.tickers_failed == 0
    assert lake.get_bars("AAA.US", Interval.DAY_1, datetime(2026, 1, 1), NOW).empty
