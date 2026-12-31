"""Upcoming-event alerts: each person hears about earnings and ex-dividend
dates of what they hold or watch, once per event."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.calendars.alerts import alert_kinds, check_event_alerts, event_hits
from stonks.calendars.store import CalendarStore
from stonks.calendars.tracking import tracked_tickers
from stonks.ingest.calendar_schemas import DividendEventRow, EarningsEventRow
from stonks.notify.prefs import EVENT_ALERT_TOPICS, EventAlertPrefStore
from stonks.notify.router import NotificationRouter

TODAY = date(2026, 10, 28)


@pytest.fixture
def people(state):
    repo = UserRepository(state)
    alice = repo.create(display_name="Alice", role=Role.TRADER, actor="service:system")
    bob = repo.create(display_name="Bob", role=Role.TRADER, actor="service:system")
    pf = PortfolioRepository(state).create(Scope.for_user(alice), name="Main")
    state.execute(
        "INSERT INTO portfolio_snapshots (portfolio_id, as_of, taken_at, cash, positions_json,"
        " total_value) VALUES (?, ?, ?, ?, ?, ?)",
        [
            pf.id,
            "2026-10-27",
            "2026-10-27T21:00:00",
            100.0,
            json.dumps({"AAPL.US": 10, "OLD.US": 0}),
            1000.0,
        ],
    )
    state.execute(
        "INSERT INTO watchlists (id, owner_id, name, tickers_json, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        ["wl_1", bob.id, "Income", json.dumps(["KO.US", "AAPL.US"]), "2026-10-01", "2026-10-01"],
    )
    return {"alice": alice, "bob": bob}


@pytest.fixture
def events(lake):
    store = CalendarStore(lake)
    store.upsert_earnings(
        [
            EarningsEventRow(
                ticker="AAPL.US",
                period_end=date(2026, 9, 30),
                report_date=date(2026, 10, 29),
                before_after_market="after",
            ),
            EarningsEventRow(
                ticker="FAR.US", period_end=date(2026, 9, 30), report_date=date(2026, 10, 29)
            ),
            EarningsEventRow(
                ticker="KO.US", period_end=date(2026, 9, 30), report_date=date(2026, 11, 20)
            ),
        ],
        source="fake",
    )
    store.upsert_dividends(
        [DividendEventRow(ticker="KO.US", ex_date=date(2026, 10, 29), amount=0.51)], source="fake"
    )
    return store


def test_kinds_are_discovered():
    assert [k.kind for k in alert_kinds()] == [
        "earnings_upcoming",
        "economic_release",
        "ex_dividend_upcoming",
    ]


def test_every_kind_names_a_switch():
    assert {k.kind: k.topic for k in alert_kinds()} == {
        "earnings_upcoming": "earnings",
        "economic_release": "economic",
        "ex_dividend_upcoming": "dividends",
    }
    assert all(k.topic in EVENT_ALERT_TOPICS for k in alert_kinds())


def test_event_hits_for_any_tickers(events):
    [hit] = event_hits("earnings_upcoming", events, ["AAPL.US"], TODAY)
    assert hit.title == "AAPL.US: earnings tomorrow"
    assert hit.body == "AAPL.US reports tomorrow, after the close."
    assert hit.dedupe_key == "event:earnings_upcoming:AAPL.US:2026-10-29"
    assert hit.deep_link == "/calendar?ticker=AAPL.US&date=2026-10-29"
    [div] = event_hits("ex_dividend_upcoming", events, ["KO.US"], TODAY)
    assert div.title == "KO.US: ex-dividend tomorrow"
    assert event_hits("earnings_upcoming", events, ["KO.US"], TODAY) == []
    assert len(event_hits("earnings_upcoming", events, ["KO.US"], TODAY, days_ahead=30)) == 1
    with pytest.raises(KeyError):
        event_hits("nope", events, ["KO.US"], TODAY)


def test_tracked_tickers_are_held_then_watched(state, people):
    assert tracked_tickers(state, people["alice"].id) == ["AAPL.US"]
    assert tracked_tickers(state, people["bob"].id) == ["KO.US", "AAPL.US"]


def test_check_sends_each_event_once(state, lake, people, events):
    router = NotificationRouter(state, channels={})
    report = check_event_alerts(lake, router, TODAY)
    # alice: AAPL earnings; bob: AAPL earnings and KO ex-dividend
    assert (report.people, report.hits, report.sent, report.repeats) == (2, 3, 3, 0)
    assert report.by_kind == {"earnings_upcoming": 2, "ex_dividend_upcoming": 1}
    again = check_event_alerts(lake, router, TODAY)
    assert (again.sent, again.repeats) == (0, 3)
    rows = state.sql(
        "SELECT user_id, category, title, deep_link FROM notification_outbox ORDER BY id"
    )
    assert {r["title"] for r in rows} == {
        "AAPL.US: earnings tomorrow",
        "KO.US: ex-dividend tomorrow",
    }
    assert all(r["category"] == "event_alert" for r in rows)


def test_a_kind_can_be_turned_off(state, lake, people, events):
    router = NotificationRouter(state, channels={})
    report = check_event_alerts(lake, router, TODAY, days_ahead={"ex_dividend_upcoming": 0})
    assert report.by_kind == {"earnings_upcoming": 2}


def test_a_person_can_turn_a_kind_off_for_themselves(state, lake, people, events):
    EventAlertPrefStore(state).set(people["bob"].id, {"earnings": False}, now=datetime.now(UTC))
    router = NotificationRouter(state, channels={})
    report = check_event_alerts(lake, router, TODAY)
    # alice still hears about AAPL earnings; bob only about the KO ex-dividend date
    assert (report.sent, report.muted) == (2, 1)
    rows = state.sql("SELECT user_id, title FROM notification_outbox ORDER BY id")
    assert {(r["user_id"], r["title"]) for r in rows} == {
        (people["alice"].id, "AAPL.US: earnings tomorrow"),
        (people["bob"].id, "KO.US: ex-dividend tomorrow"),
    }


# ---- moved and cancelled events (REQ-NOTIF-EVENT-5) --------------------------------------


def _aapl(day: date) -> EarningsEventRow:
    return EarningsEventRow(
        ticker="AAPL.US",
        period_end=date(2026, 9, 30),
        report_date=day,
        before_after_market="after",
    )


def _titles(state, user) -> list[str]:
    rows = state.sql(
        "SELECT title FROM notification_outbox WHERE user_id = ? ORDER BY id", [user.id]
    )
    return [r["title"] for r in rows]


def test_a_date_that_moved_near_sends_one_update_and_no_second_alert(state, lake, people, events):
    router = NotificationRouter(state, channels={})
    check_event_alerts(lake, router, TODAY)
    events.upsert_earnings([_aapl(date(2026, 10, 30))], source="fake")
    report = check_event_alerts(lake, router, TODAY)
    assert (report.moved, report.sent) == (2, 2)
    for day in (28, 29, 30):
        assert check_event_alerts(lake, router, date(2026, 10, day)).by_kind == {}
    assert _titles(state, people["alice"]) == [
        "AAPL.US: earnings tomorrow",
        "AAPL.US: earnings moved to 2026-10-30",
    ]
    [body] = state.sql(
        "SELECT body FROM notification_outbox WHERE user_id = ? AND title LIKE '%moved%'",
        [people["alice"].id],
    )
    assert body["body"] == (
        "AAPL.US now reports on 2026-10-30, after the close"
        " (the market closes at 20:00 UTC), not on 2026-10-29."
    )


def test_a_date_that_moved_far_is_told_once_and_reminded_when_near(state, lake, people, events):
    router = NotificationRouter(state, channels={})
    check_event_alerts(lake, router, TODAY)
    events.upsert_earnings([_aapl(date(2026, 11, 12))], source="fake")
    for day in (28, 29, 30):
        check_event_alerts(lake, router, date(2026, 10, day))
    assert _titles(state, people["alice"])[1:] == ["AAPL.US: earnings moved to 2026-11-12"]
    check_event_alerts(lake, router, date(2026, 11, 11))
    check_event_alerts(lake, router, date(2026, 11, 12))
    assert _titles(state, people["alice"])[2:] == ["AAPL.US: earnings tomorrow"]


def test_a_date_that_moves_back_is_told_too(state, lake, people, events):
    router = NotificationRouter(state, channels={})
    for day in (29, 30, 29):
        events.upsert_earnings([_aapl(date(2026, 10, day))], source="fake")
        check_event_alerts(lake, router, TODAY)
    assert _titles(state, people["alice"]) == [
        "AAPL.US: earnings tomorrow",
        "AAPL.US: earnings moved to 2026-10-30",
        "AAPL.US: earnings moved to 2026-10-29",
    ]


def test_a_move_before_the_person_heard_is_an_ordinary_alert(state, lake, people, events):
    events.upsert_earnings([_aapl(date(2026, 10, 30))], source="fake")
    check_event_alerts(lake, NotificationRouter(state, channels={}), TODAY)
    assert _titles(state, people["alice"]) == ["AAPL.US: earnings on 2026-10-30"]


def test_a_muted_person_hears_no_update(state, lake, people, events):
    router = NotificationRouter(state, channels={})
    check_event_alerts(lake, router, TODAY)
    EventAlertPrefStore(state).set(people["alice"].id, {"earnings": False}, now=datetime.now(UTC))
    events.upsert_earnings([_aapl(date(2026, 10, 30))], source="fake")
    check_event_alerts(lake, router, TODAY)
    assert len(_titles(state, people["alice"])) == 1


def test_a_cancelled_event_sends_nothing_more(state, lake, people, events):
    router = NotificationRouter(state, channels={})
    check_event_alerts(lake, router, TODAY)
    before = len(state.sql("SELECT 1 FROM notification_outbox"))
    seen = datetime(2026, 10, 28, 12)
    other = EarningsEventRow(
        ticker="FAR.US", period_end=date(2026, 9, 30), report_date=date(2026, 10, 29)
    )
    window = (date(2026, 10, 21), date(2026, 11, 5))
    # AAPL.US is gone from the answer. KO.US reports after its last day.
    gone = events.withdraw_unlisted("earnings", [other], *window, source="fake", known_at=seen)
    assert gone == 1
    days = (date(2026, 10, 1), date(2026, 12, 1))
    assert [e.ticker for e in events.earnings(*days)] == ["FAR.US", "KO.US"]
    check_event_alerts(lake, router, TODAY)
    assert len(state.sql("SELECT 1 FROM notification_outbox")) == before
    # Listed again on another day: the person hears the new date.
    events.upsert_earnings([_aapl(date(2026, 11, 4))], source="fake")
    check_event_alerts(lake, router, TODAY)
    assert _titles(state, people["alice"])[-1] == "AAPL.US: earnings moved to 2026-11-04"


def test_an_empty_or_cut_answer_withdraws_nothing(lake, events):
    seen = datetime(2026, 10, 28, 12)
    window = (date(2026, 10, 21), date(2026, 11, 5))
    many = [
        EarningsEventRow(
            ticker=f"T{i}.US", period_end=date(2026, 9, 30), report_date=date(2026, 11, 2)
        )
        for i in range(60)
    ]
    events.upsert_earnings(many, source="fake")
    for answer in ([], many[:5]):
        assert (
            events.withdraw_unlisted("earnings", answer, *window, source="fake", known_at=seen) == 0
        )
    # Another source's rows are not this one's to withdraw.
    assert events.withdraw_unlisted("earnings", many, *window, source="b", known_at=seen) == 0
    [ko] = events.dividends(*window)
    other = DividendEventRow(ticker="PEP.US", ex_date=date(2026, 10, 30))
    assert ko.ticker == "KO.US"
    assert (
        events.withdraw_unlisted("dividends", [other], *window, source="fake", known_at=seen) == 1
    )
    assert events.dividends(*window) == []


# ---- the person's own time zone (REQ-NOTIF-EVENT-4) -----------------------------------


def test_earnings_say_the_day_and_the_market_edge_in_the_persons_zone(state, lake, people, events):
    repo = UserRepository(state)
    repo.set_timezone(people["alice"].id, "Asia/Tokyo", actor="test")
    repo.set_timezone(people["bob"].id, "Europe/Berlin", actor="test")
    router = NotificationRouter(state, channels={})
    check_event_alerts(lake, router, TODAY)
    rows = state.sql(
        "SELECT user_id, title, body FROM notification_outbox WHERE category = 'event_alert'"
    )
    earnings = {r["user_id"]: (r["title"], r["body"]) for r in rows if "earnings" in r["title"]}
    # 16:00 in New York on Oct 29 is 05:00 on Oct 30 in Tokyo.
    assert earnings[people["alice"].id] == (
        "AAPL.US: earnings on 2026-10-30",
        "AAPL.US reports on 2026-10-30, after the close (the market closes at 05:00 Tokyo time).",
    )
    assert earnings[people["bob"].id] == (
        "AAPL.US: earnings tomorrow",
        "AAPL.US reports tomorrow, after the close (the market closes at 21:00 Berlin time).",
    )


# ---- the fan-out at scale (REQ-UNIV-CAL-22) --------------------------------------------


def test_one_persons_failure_never_blocks_the_rest(state, lake, people, events, monkeypatch):
    router = NotificationRouter(state, channels={})
    real = router.publish

    def publish(event):
        if event.audience.user_ids == (people["alice"].id,):
            raise RuntimeError("the outbox is locked")
        return real(event)

    monkeypatch.setattr(router, "publish", publish)
    report = check_event_alerts(lake, router, TODAY)
    assert report.failed == 1
    rows = state.sql("SELECT DISTINCT user_id FROM notification_outbox")
    assert {r["user_id"] for r in rows} == {people["bob"].id}


@pytest.mark.slow
def test_the_fan_out_for_a_thousand_people_ends_well_inside_five_minutes(state, lake, events):
    import time

    now = "2026-10-01T00:00:00+00:00"
    with state.transaction():
        for i in range(1000):
            state.execute(
                "INSERT INTO users (id, display_name, role, kind, status, created_at)"
                " VALUES (?, ?, 'trader', 'human', 'active', ?)",
                [f"usr_{i:04d}", f"P{i}", now],
            )
            state.execute(
                "INSERT INTO watchlists (id, owner_id, name, tickers_json, created_at, updated_at)"
                " VALUES (?, ?, 'W', ?, ?, ?)",
                [f"wl_{i:04d}", f"usr_{i:04d}", json.dumps(["AAPL.US", "KO.US"]), now, now],
            )
    router = NotificationRouter(state, channels={})
    began = time.monotonic()
    report = check_event_alerts(lake, router, TODAY)
    took = time.monotonic() - began
    assert report.people == 1000 and report.sent == 2000 and report.failed == 0
    # The bound is 5 minutes. A tenth of it leaves room for a slow runner.
    assert took < 30, f"the fan-out took {took:.0f} s"
