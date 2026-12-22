"""Confirm card previews for the chat (CHAT-GENUI-15, CHAT-GENUI-21): a price
alert shows the resolved instrument, level, direction and channels, and a
heavy lab job shows its trial budget and an estimated duration."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime

import pandas as pd
import pytest

from stonks.app import assistant_previews as previews
from stonks.notify.prefs import Preference, PreferenceStore
from stonks.store.state import SqliteState

USER = "usr_alice"


class _Lake:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def sql(self, query: str, params: list[object]) -> pd.DataFrame:
        return pd.DataFrame(
            [r for r in self.rows if r["id"] == params[0]], columns=["name", "currency", "id"]
        )


def _lake(rows):
    @contextmanager
    def open_lake():
        yield _Lake(rows)

    return open_lake


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        s.execute(
            "INSERT INTO users (id, email, display_name, role, status, created_at)"
            " VALUES (?, 'a@example.test', 'A', 'trader', 'active', '2026-12-01T00:00:00+00:00')",
            [USER],
        )
        yield s


def _value(preview, label):
    return next(line["value"] for line in preview["lines"] if line["label"] == label)


def test_a_price_alert_preview_resolves_the_instrument_level_and_channels(state, monkeypatch):
    monkeypatch.setattr(previews, "offered_channel_names", lambda: ["smtp", "telegram", "webpush"])
    monkeypatch.setattr(
        previews,
        "channel_defaults",
        lambda: {"smtp": (False, True), "telegram": (True, False), "webpush": (True, False)},
    )
    PreferenceStore(state).set(
        USER, [Preference("price_alert", "telegram", False)], now=datetime.now(UTC)
    )
    lake = _lake([{"id": "AAPL.US", "name": "Apple Inc", "currency": "USD"}])
    out = previews.price_alert_preview(
        state, USER, {"ticker": "aapl.us", "condition": "crosses_below", "level": 180}, lake=lake
    )
    assert _value(out, "Instrument") == "AAPL.US, Apple Inc"
    assert _value(out, "When") == "Falls below 180.00 USD"
    assert _value(out, "Fires") == "Once"
    assert _value(out, "Sent to") == "In the app, Push"


def test_an_unknown_ticker_or_a_busy_lake_still_gives_a_card(state):
    out = previews.price_alert_preview(
        state, USER, {"ticker": "ZZZ.US", "condition": "crosses_above", "level": 5}, lake=_lake([])
    )
    assert _value(out, "Instrument") == "ZZZ.US (not found in Stonks)"
    assert _value(out, "When") == "Rises above 5.00"

    @contextmanager
    def busy():
        raise RuntimeError("locked")
        yield

    out = previews.price_alert_preview(
        state,
        USER,
        {"ticker": "AAPL.US", "condition": "moves_pct", "pct": 5, "window_days": 3},
        lake=busy,
    )
    assert _value(out, "Instrument") == "AAPL.US"
    assert _value(out, "When") == "Moves 5% within 3 days"


def _run(state, run_id, started, finished, budget):
    state.execute(
        "INSERT INTO lab_runs (id, strategy_class, budget, started_at, finished_at)"
        " VALUES (?, 'x:Y', ?, ?, ?)",
        [run_id, budget, started, finished],
    )


def test_a_heavy_job_preview_gives_the_budget_and_a_duration_from_recent_runs(state):
    assert previews.heavy_job_preview(
        state, "run_lab", {"budget": 40}, research_max_trials=200
    ) == {"job": {"trials": 40, "estimatedSeconds": None}}
    _run(state, "lab_1", "2026-12-01T10:00:00+00:00", "2026-12-01T10:01:40+00:00", 20)  # 5 s
    _run(state, "lab_2", "2026-12-01T11:00:00+00:00", "2026-12-01T11:03:20+00:00", 20)  # 10 s
    _run(state, "lab_3", "2026-12-01T12:00:00+00:00", None, 20)  # still running
    out = previews.heavy_job_preview(state, "run_lab", {"budget": 40}, research_max_trials=200)
    assert out == {"job": {"trials": 40, "estimatedSeconds": 300.0}}
    sweep = previews.heavy_job_preview(
        state, "run_sweep", {"budget": 10, "strategies": ["a", "b", "c"]}, research_max_trials=200
    )
    assert sweep["job"]["trials"] == 30
    research = previews.heavy_job_preview(
        state, "start_research", {"max_trials": 500}, research_max_trials=200
    )
    assert research["job"]["trials"] == 200
