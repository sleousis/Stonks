"""Event rules of the price alert editor (REQ-NOTIF-EVENT-3): earnings or an
ex-dividend date within some days, on any ticker or watchlist."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest

from stonks.accounts import Role, UserRepository
from stonks.calendars.store import CalendarStore
from stonks.ingest.calendar_schemas import DividendEventRow, EarningsEventRow
from stonks.notify.events import Event
from stonks.price_alerts import run_price_alerts

NOW = datetime(2026, 10, 20, 22, tzinfo=UTC)


@pytest.fixture
def owner(state) -> str:
    return (
        UserRepository(state).create(display_name="Ann", role=Role.TRADER, actor="service:test").id
    )


@pytest.fixture
def store(lake) -> CalendarStore:
    out = CalendarStore(lake)
    out.upsert_earnings([_report(date(2026, 10, 29))], source="fake")
    out.upsert_dividends(
        [DividendEventRow(ticker="KO.US", ex_date=date(2026, 10, 23))], source="fake"
    )
    return out


def _report(day: date, ticker: str = "AAPL.US", period=date(2026, 9, 30)) -> EarningsEventRow:
    return EarningsEventRow(ticker=ticker, period_end=period, report_date=day)


def _rule(state, owner, rid="pal_1", condition="earnings_within", days=7, trigger="once", **kw):
    row = {
        "id": rid,
        "owner_id": owner,
        "target_kind": "ticker",
        "ticker": "AAPL.US",
        "condition": condition,
        "days_ahead": days,
        "trigger_mode": trigger,
        "created_at": NOW.isoformat(),
        "updated_at": NOW.isoformat(),
        **kw,
    }
    marks = ", ".join("?" for _ in row)
    state.execute(
        f"INSERT INTO price_alert_rules ({', '.join(row)}) VALUES ({marks})", list(row.values())
    )


def _run(state, lake, day: int, sent: list[Event], month: int = 10):
    return run_price_alerts(state, lake, as_of=date(2026, month, day), publish=sent.append, now=NOW)


def _enabled(state) -> int:
    return state.sql("SELECT enabled FROM price_alert_rules")[0]["enabled"]


def test_fires_once_inside_the_lead_time_and_turns_off(state, lake, owner, store):
    _rule(state, owner, name="Results")
    sent: list[Event] = []
    assert _run(state, lake, 21, sent).fired == 0
    out = _run(state, lake, 22, sent)
    assert (out.rules, out.fired, out.published, out.stale) == (1, 1, 1, 0)
    [event] = sent
    assert event.category == "price_alert" and event.audience.user_ids == (owner,)
    assert event.title == "AAPL.US: earnings on 2026-10-29"
    assert event.body == "Results: AAPL.US reports on 2026-10-29."
    [row] = state.sql("SELECT id, price, event_date FROM price_alert_events")
    assert (row["price"], row["event_date"]) == (None, "2026-10-29")
    assert event.deep_link == f"/charts/AAPL.US?alert=price.{row['id']}"
    assert _enabled(state) == 0


def test_every_fires_once_per_event(state, lake, owner, store):
    store.upsert_earnings([_report(date(2027, 1, 28), period=date(2026, 12, 31))], source="fake")
    _rule(state, owner, trigger="every")
    sent: list[Event] = []
    for day in (22, 23, 29):
        _run(state, lake, day, sent)
    assert len(sent) == 1 and _enabled(state) == 1
    run_price_alerts(state, lake, as_of=date(2027, 1, 25), publish=sent.append, now=NOW)
    assert [e.title for e in sent][1:] == ["AAPL.US: earnings on 2027-01-28"]


def test_a_watchlist_rule_reads_every_ticker(state, lake, owner, store):
    state.execute(
        "INSERT INTO watchlists (id, owner_id, name, tickers_json, created_at, updated_at)"
        " VALUES ('wl_1', ?, 'Income', ?, '2026-10-01', '2026-10-01')",
        [owner, json.dumps(["KO.US", "AAPL.US"])],
    )
    _rule(
        state,
        owner,
        condition="ex_dividend_within",
        days=3,
        target_kind="watchlist",
        ticker=None,
        watchlist_id="wl_1",
    )
    sent: list[Event] = []
    _run(state, lake, 20, sent)
    assert [e.title for e in sent] == ["KO.US: ex-dividend on 2026-10-23"]


def test_a_moved_report_sends_one_update_also_after_the_rule_turned_off(state, lake, owner, store):
    _rule(state, owner)
    sent: list[Event] = []
    _run(state, lake, 22, sent)
    store.upsert_earnings([_report(date(2026, 11, 5))], source="fake")
    _run(state, lake, 23, sent)
    _run(state, lake, 26, sent)
    assert [e.title for e in sent][1:] == ["AAPL.US: earnings moved to 2026-11-05"]
    assert sent[1].body == "AAPL.US now reports on 2026-11-05, not on 2026-10-29."


def test_a_rule_that_goes_on_reminds_of_a_far_new_date_when_it_is_near(state, lake, owner, store):
    _rule(state, owner, trigger="every")
    sent: list[Event] = []
    _run(state, lake, 22, sent)
    store.upsert_earnings([_report(date(2026, 11, 20))], source="fake")
    for month, day in ((10, 23), (10, 26), (11, 13), (11, 16)):
        _run(state, lake, day, sent, month)
    assert [e.title for e in sent] == [
        "AAPL.US: earnings on 2026-10-29",
        "AAPL.US: earnings moved to 2026-11-20",
        "AAPL.US: earnings on 2026-11-20",
    ]


def test_a_rule_switched_off_by_hand_hears_no_update(state, lake, owner, store):
    _rule(state, owner, trigger="every")
    sent: list[Event] = []
    _run(state, lake, 22, sent)
    state.execute("UPDATE price_alert_rules SET enabled = 0")
    store.upsert_earnings([_report(date(2026, 11, 5))], source="fake")
    _run(state, lake, 23, sent)
    assert len(sent) == 1


def test_a_one_time_rule_its_owner_switched_off_later_hears_no_update(state, lake, owner, store):
    _rule(state, owner)
    sent: list[Event] = []
    _run(state, lake, 22, sent)  # it told, and turned itself off
    # The owner turned it on again, then off.
    state.execute(
        "UPDATE price_alert_rules SET enabled = 0, updated_at = '2026-10-21T09:00:00+00:00'"
    )
    store.upsert_earnings([_report(date(2026, 11, 5))], source="fake")
    _run(state, lake, 23, sent)
    assert len(sent) == 1


def test_a_rule_and_its_update_say_the_day_in_the_owners_zone(state, lake, owner, store):
    """REQ-NOTIF-EVENT-4: after the close in New York is the next day in Tokyo."""
    UserRepository(state).set_timezone(owner, "Asia/Tokyo", actor="test")

    def report(day: date) -> EarningsEventRow:
        return _report(day).model_copy(update={"before_after_market": "after"})

    store.upsert_earnings([report(date(2026, 10, 29))], source="fake")
    _rule(state, owner)
    sent: list[Event] = []
    _run(state, lake, 22, sent)
    store.upsert_earnings([report(date(2026, 11, 5))], source="fake")
    _run(state, lake, 23, sent)
    assert [e.title for e in sent] == [
        "AAPL.US: earnings on 2026-10-30",
        "AAPL.US: earnings moved to 2026-11-06",
    ]
    assert "Tokyo time" in sent[1].body and sent[1].body.endswith("not on 2026-10-30.")
    # The rows keep the exchange's own date.
    rows = state.sql("SELECT event_date FROM price_alert_events ORDER BY id")
    assert [r["event_date"] for r in rows] == ["2026-10-29", "2026-11-05"]


def test_a_minute_run_leaves_the_event_rules_alone(state, lake, owner, store):
    _rule(state, owner)
    sent: list[Event] = []
    out = run_price_alerts(
        state, lake, as_of=date(2026, 10, 22), publish=sent.append, now=NOW, intraday=True
    )
    assert (out.rules, sent) == (0, [])
