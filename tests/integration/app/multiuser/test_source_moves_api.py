"""Price source moves over the API (REQ-DATA-LOSS-6): admins only, a
difference is held, and every step is in the audit log."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.fixtures.universes import bars, seed_daily_bars

URL = "/api/source-moves"
BODY = {"ticker": "MOVE.US", "to_source": "yahoo", "reason": "the data plan ends"}


@pytest.fixture
def stored(settings, fake_source):
    """200 days of MOVE.US, and the same prices at the new source."""
    today = datetime.now(UTC).date()
    start = today - timedelta(days=200)
    with DuckDBLake(settings.lake.path) as lake:
        seed_daily_bars(lake, "MOVE.US", start, today, close=20.0)

    def serve(close: float) -> None:
        fake_source.fetch_prices = lambda ticker, since=None, until=None: bars(
            ticker, since, until, close
        )

    serve(20.0)
    return serve


def _actions(settings) -> list[str]:
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT action FROM audit_log WHERE target_kind = 'source_move'")
    return [r["action"] for r in rows]


def test_only_admins_move_a_ticker(client, people, stored):
    alice = people["alice"]["headers"]
    assert client.get(URL, headers=alice).status_code == 403
    assert client.post(URL, json=BODY, headers=alice).status_code == 403
    end = {"decision": "end", "reason": "back"}
    assert client.post(f"{URL}/1/decide", json=end, headers=alice).status_code == 403


def test_a_move_that_agrees_starts_and_can_end(client, settings, people, stored):
    ada = people["ada"]["headers"]
    made = client.post(URL, json=BODY, headers=ada)
    assert made.status_code == 201, made.text
    move = made.json()
    assert move["status"] == "active" and move["sessions"] == 60
    assert client.post(URL, json=BODY, headers=ada).status_code == 409
    end = {"decision": "end", "reason": "the plan was renewed"}
    done = client.post(f"{URL}/{move['id']}/decide", json=end, headers=ada)
    assert done.status_code == 200 and done.json()["status"] == "ended"
    assert client.get(URL, headers=ada).json()["items"][0]["status"] == "ended"
    assert _actions(settings) == ["source_move.started", "source_move.end"]


def test_a_move_that_differs_waits_for_an_admin(client, settings, people, stored):
    ada = people["ada"]["headers"]
    stored(20.2)
    held = client.post(URL, json=BODY, headers=ada).json()
    assert held["status"] == "held" and held["differing"] == 60
    assert held["worst_gap"] == pytest.approx(0.01)
    yes = {"decision": "approve", "reason": "a known currency rounding"}
    done = client.post(f"{URL}/{held['id']}/decide", json=yes, headers=ada).json()
    assert done["status"] == "active" and done["decide_reason"] == "a known currency rounding"
    assert client.post(f"{URL}/{held['id']}/decide", json=yes, headers=ada).status_code == 409
    assert _actions(settings) == ["source_move.held", "source_move.approve"]


def test_bad_asks_are_refused_in_words(client, people, stored):
    ada = people["ada"]["headers"]
    for body, status in (
        ({**BODY, "to_source": "eodhd"}, 422),
        ({**BODY, "to_source": "nobody"}, 422),
        ({**BODY, "ticker": "NOTHING.US"}, 422),
        ({**BODY, "reason": "  "}, 422),
    ):
        assert client.post(URL, json=body, headers=ada).status_code == status, body
    no = {"decision": "refuse", "reason": "why not"}
    assert client.post(f"{URL}/99/decide", json=no, headers=ada).status_code == 404
