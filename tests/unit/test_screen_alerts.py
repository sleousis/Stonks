"""Scheduled screen alerts (roadmap 23.17): a saved screen runs on a
schedule and notifies its owner about names that newly match."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from stonks.accounts import Role, UserRepository
from stonks.notify.events import Event
from stonks.scheduling.config import default_jobs
from stonks.screener.alerts import (
    ScreenAlertFinding,
    finding_event,
    is_due,
    load_alerts,
    run_screen_alerts,
)
from stonks.screener.settings import ScreenerSettings
from stonks.screener.spec import ScreenSpec
from stonks.store.state import SqliteState

NOW = datetime(2026, 9, 28, 22, 0, tzinfo=UTC)
MONDAY = date(2026, 9, 28)


@pytest.fixture
def state(tmp_path):
    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    yield s
    s.close()


@pytest.fixture
def owner(state) -> str:
    return (
        UserRepository(state)
        .create(display_name="Ann", role=Role.TRADER, actor="test", email="a@x.io")
        .id
    )


def _screen(state, owner, sid="scr_1", name="Cheap", cadence="daily", weekday=None, enabled=1):
    now = NOW.isoformat()
    state.execute(
        "INSERT INTO screens (id, owner_id, name, spec_json, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        [sid, owner, name, json.dumps({"sort_by": "price"}), now, now],
    )
    state.execute(
        "INSERT INTO screen_alerts (screen_id, owner_id, enabled, cadence, weekday, created_at,"
        " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [sid, owner, enabled, cadence, weekday, now, now],
    )


class Runner:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls: list[date] = []

    def __call__(self, spec: ScreenSpec, as_of: date) -> list[str]:
        assert isinstance(spec, ScreenSpec)
        self.calls.append(as_of)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_first_run_sets_a_baseline_and_sends_nothing(state, owner):
    _screen(state, owner)
    sent: list[Event] = []
    out = run_screen_alerts(
        state, as_of=MONDAY, run=Runner([["AAA.US", "BBB.US"]]), publish=sent.append, now=NOW
    )
    assert (out.ran, out.baselines, out.fired, out.published) == (1, 1, 0, 0)
    assert sent == []
    rows = state.sql("SELECT ticker FROM screen_alert_matches ORDER BY ticker")
    assert [r["ticker"] for r in rows] == ["AAA.US", "BBB.US"]


def test_new_names_notify_the_owner_once(state, owner):
    _screen(state, owner)
    runner = Runner([["AAA.US"], ["AAA.US", "CCC.US", "DDD.US"], ["AAA.US", "CCC.US"]])
    sent: list[Event] = []
    run_screen_alerts(state, as_of=date(2026, 9, 25), run=runner, publish=sent.append, now=NOW)
    out = run_screen_alerts(state, as_of=MONDAY, run=runner, publish=sent.append, now=NOW)
    assert (out.fired, out.published) == (1, 1)
    assert out.findings[0].new == ("CCC.US", "DDD.US")
    event = sent[0]
    assert event.category == "screen_alert"
    assert event.audience.user_ids == (owner,)
    assert "2 new" in event.title and "Cheap" in event.title
    [row] = state.sql("SELECT id FROM screen_alert_events")
    assert "CCC.US" in event.body and event.deep_link == f"/charts/CCC.US?alert=screen.{row['id']}"
    # The same day again does nothing: the alert already ran on it.
    again = run_screen_alerts(state, as_of=MONDAY, run=runner, publish=sent.append, now=NOW)
    assert again.ran == 0 and len(sent) == 1
    # A name that left and nothing new: no alert, and it leaves the set.
    later = run_screen_alerts(
        state, as_of=date(2026, 9, 29), run=runner, publish=sent.append, now=NOW
    )
    assert later.fired == 0 and len(sent) == 1
    rows = state.sql("SELECT ticker FROM screen_alert_matches ORDER BY ticker")
    assert [r["ticker"] for r in rows] == ["AAA.US", "CCC.US"]
    events = state.sql("SELECT as_of, tickers_json, matched FROM screen_alert_events")
    assert [(e["as_of"], json.loads(e["tickers_json"]), e["matched"]) for e in events] == [
        ("2026-09-28", ["CCC.US", "DDD.US"], 3)
    ]


def test_weekly_alerts_run_on_their_weekday_only(state, owner):
    _screen(state, owner, cadence="weekly", weekday=2)
    [rule] = load_alerts(state)
    assert not is_due(rule, MONDAY)
    assert is_due(rule, date(2026, 9, 30))
    runner = Runner([["AAA.US"]])
    out = run_screen_alerts(state, as_of=MONDAY, run=runner, publish=lambda e: None, now=NOW)
    assert out.ran == 0 and runner.calls == []


def test_switched_off_alerts_and_disabled_people_are_skipped(state, owner):
    _screen(state, owner, enabled=0)
    assert load_alerts(state) == []
    other = (
        UserRepository(state)
        .create(display_name="Bo", role=Role.TRADER, actor="test", email="b@x.io")
        .id
    )
    _screen(state, other, sid="scr_2", name="Other")
    state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [other])
    assert load_alerts(state) == []


def test_a_failing_screen_records_the_error_and_the_rest_still_run(state, owner):
    _screen(state, owner, sid="scr_1", name="Broken")
    _screen(state, owner, sid="scr_2", name="Fine")
    runner = Runner([ValueError("too many candidates"), ["AAA.US"]])
    out = run_screen_alerts(state, as_of=MONDAY, run=runner, publish=lambda e: None, now=NOW)
    assert out.failed == 1 and out.baselines == 1
    rows = {r["screen_id"]: r for r in state.sql("SELECT * FROM screen_alerts")}
    assert "too many candidates" in rows["scr_1"]["last_error"]
    assert rows["scr_1"]["last_as_of"] is None
    assert rows["scr_2"]["last_error"] is None and rows["scr_2"]["last_as_of"] == "2026-09-28"


def test_a_publish_failure_keeps_the_event(state, owner):
    _screen(state, owner)

    def boom(event: Event) -> None:
        raise RuntimeError("router down")

    runner = Runner([["AAA.US"], ["AAA.US", "BBB.US"]])
    run_screen_alerts(state, as_of=date(2026, 9, 25), run=runner, publish=boom, now=NOW)
    out = run_screen_alerts(state, as_of=MONDAY, run=runner, publish=boom, now=NOW)
    assert (out.fired, out.published) == (1, 0)
    assert len(state.sql("SELECT * FROM screen_alert_events")) == 1


def test_the_event_names_at_most_a_few_tickers():
    from stonks.screener.alerts import ScreenAlertFinding

    finding = ScreenAlertFinding(
        screen_id="scr_1",
        owner_id="usr_a",
        name="Momentum",
        as_of=MONDAY,
        new=tuple(f"T{i}.US" for i in range(9)),
        matched=20,
    )
    event = finding_event(finding, 3)
    assert event.title == "9 new names in Momentum"
    assert event.body.startswith("T0.US, T1.US, T2.US, T3.US, T4.US and 4 more")
    assert event.dedupe_key == "screen:scr_1:2026-09-28"


# ---- research only, bounded in time (REQ-UNIV-SALRT-7, REQ-UNIV-SALRT-8) -----------------


def test_the_text_says_research_match_and_never_nudges():
    event = finding_event(
        ScreenAlertFinding("scr_1", "usr_1", "Cheap", MONDAY, ("AAA.US", "BBB.US"), 7),
        3,
    )
    assert event.body == (
        "AAA.US, BBB.US now match. 7 match in all. This is a research match, not a signal to trade."
    )
    words = set(f"{event.title} {event.body}".lower().replace(".", " ").split())
    assert not words & {"buy", "sell", "order", "orders", "now!", "opportunity", "recommend"}
    # It opens the first name's page (REQ-UX-XAREA-5), never an order ticket.
    assert event.deep_link == "/charts/AAA.US?alert=screen.3"


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_the_run_stops_at_its_budget_and_the_missed_alert_goes_first_next_time(state, owner):
    for i in (1, 2, 3):
        _screen(state, owner, sid=f"scr_{i}", name=f"S{i}")
        state.execute(
            "UPDATE screen_alerts SET updated_at = ? WHERE screen_id = ?",
            [f"2026-09-2{i}T00:00:00+00:00", f"scr_{i}"],
        )
    clock = Clock()
    ran: list[str] = []

    def run(spec: ScreenSpec, as_of: date) -> list[str]:
        ran.append("x")
        clock.now += 60
        return ["AAA.US"]

    kwargs = {"publish": lambda e: None, "run_seconds": 100, "monotonic": clock}
    out = run_screen_alerts(state, as_of=MONDAY, run=run, now=NOW, **kwargs)
    assert (out.ran, out.failed) == (2, 1) and len(ran) == 2
    errors = {
        r["screen_id"]: r["last_error"]
        for r in state.sql("SELECT screen_id, last_error FROM screen_alerts")
    }
    assert errors["scr_1"] is None and errors["scr_2"] is None
    assert "ran out of time" in errors["scr_3"]
    # The one that had no turn is first in line the next day.
    assert next(r.screen_id for r in load_alerts(state)) == "scr_3"


def test_the_default_budget_fits_between_the_job_and_the_tick():
    offsets = {j.name: j.trigger.offset_minutes for j in default_jobs() if j.name in SLOT}
    gap = (offsets["tick"] - offsets["screen_alerts"]) * 60
    s = ScreenerSettings()
    assert s.max_alerts == 20
    # The last screen may start just before the budget ends.
    assert s.alert_run_seconds + s.alert_seconds < gap


SLOT = ("screen_alerts", "tick")


# ---- drop-outs (REQ-UNIV-SALRT-6, REQ-NOTIF-SCREEN-7) -----------------------------------


def _drop_outs_on(state, sid="scr_1"):
    state.execute("UPDATE screen_alerts SET notify_dropped = 1 WHERE screen_id = ?", [sid])


def test_names_that_left_are_told_only_when_the_alert_asks(state, owner):
    _screen(state, owner)
    _screen(state, owner, sid="scr_2", name="Told")
    _drop_outs_on(state, "scr_2")
    runner = Runner([["AAA.US", "BBB.US"]] * 2 + [["AAA.US"]] * 2)
    sent: list[Event] = []
    run_screen_alerts(state, as_of=date(2026, 9, 25), run=runner, publish=sent.append, now=NOW)
    out = run_screen_alerts(state, as_of=MONDAY, run=runner, publish=sent.append, now=NOW)
    assert (out.fired, len(sent)) == (1, 1)
    [event] = sent
    assert event.title == "1 name left Told"
    assert event.body.startswith("BBB.US no longer matches. 1 match in all.")
    assert event.deep_link is not None and event.deep_link.startswith(
        "/charts/BBB.US?alert=screen."
    )
    [row] = state.sql("SELECT screen_id, tickers_json, dropped_json FROM screen_alert_events")
    assert tuple(row) == ("scr_2", "[]", '["BBB.US"]')


def test_new_names_and_drop_outs_are_one_notification(state, owner):
    _screen(state, owner)
    _drop_outs_on(state)
    runner = Runner([["AAA.US", "BBB.US", "CCC.US"], ["AAA.US", "DDD.US"]])
    sent: list[Event] = []
    run_screen_alerts(state, as_of=date(2026, 9, 25), run=runner, publish=sent.append, now=NOW)
    run_screen_alerts(state, as_of=MONDAY, run=runner, publish=sent.append, now=NOW)
    [event] = sent
    assert event.title == "Cheap: 1 new name, 2 left"
    assert "DDD.US now match. BBB.US, CCC.US no longer match. 2 match in all." in event.body
    assert event.deep_link is not None and event.deep_link.startswith("/charts/DDD.US")


def test_a_first_run_has_no_drop_outs_and_a_failed_run_loses_none(state, owner):
    _screen(state, owner)
    _drop_outs_on(state)
    runner = Runner([["AAA.US"], RuntimeError("lake"), []])
    sent: list[Event] = []
    for day in (24, 25, 28):
        run_screen_alerts(state, as_of=date(2026, 9, day), run=runner, publish=sent.append, now=NOW)
    assert [e.title for e in sent] == ["1 name left Cheap"]


# ---- holidays, failures, roles (REQ-NOTIF-SCREEN-6, -9, REQ-UNIV-SALRT-9, -10) -----------

#: 2026-11-26 is Thanksgiving, a Thursday the NYSE is closed.
THANKSGIVING = date(2026, 11, 26)


def _xnys(day: date) -> bool:
    from stonks.scheduling.calendar import get_calendar

    return get_calendar("XNYS").is_trading_day(day)


def test_a_weekly_alert_on_a_holiday_runs_on_the_next_trading_day_of_that_week(state, owner):
    _screen(state, owner, cadence="weekly", weekday=THANKSGIVING.weekday())
    [rule] = load_alerts(state)
    friday = date(2026, 11, 27)
    assert is_due(rule, friday, is_session=_xnys)
    # Without a calendar the old rule holds: the weekday only.
    assert not is_due(rule, friday)
    # A normal week: the day after the weekday is not a catch-up day.
    assert not is_due(rule, date(2026, 11, 20), is_session=_xnys)
    # Once it ran in that week, it does not run again.
    ran = replace(rule, last_as_of=friday)
    assert not is_due(ran, date(2026, 11, 28), is_session=_xnys)
    runner = Runner([["AAA.US"]])
    out = run_screen_alerts(
        state, as_of=friday, run=runner, publish=lambda e: None, now=NOW, is_session=_xnys
    )
    assert out.ran == 1 and runner.calls == [friday]


def test_three_failures_in_a_row_tell_the_owner_once(state, owner):
    _screen(state, owner, name="Broken")
    days = [date(2026, 9, 21 + i) for i in range(5)]
    runner = Runner([ValueError("the universe was deleted")] * 5)
    sent: list[Event] = []
    for day in days:
        run_screen_alerts(state, as_of=day, run=runner, publish=sent.append, now=NOW)
    assert len(sent) == 1
    event = sent[0]
    assert event.category == "screen_alert" and event.audience.user_ids == (owner,)
    assert "Broken" in event.title
    assert "the universe was deleted" in event.body
    row = state.sql("SELECT failures, last_run_at, last_error FROM screen_alerts")[0]
    assert row["failures"] == 5 and row["last_run_at"] == NOW.isoformat(timespec="seconds")
    # A run that works starts the count again.
    ok = Runner([["AAA.US"]])
    run_screen_alerts(state, as_of=date(2026, 9, 28), run=ok, publish=sent.append, now=NOW)
    row = state.sql("SELECT failures, last_error FROM screen_alerts")[0]
    assert row["failures"] == 0 and row["last_error"] is None


def test_an_unexpected_failure_is_told_in_plain_words(state, owner):
    """The note can leave by email or Telegram, so a raw error that names a
    file or a host stays in the log."""
    _screen(state, owner)
    runner = Runner([OSError("cannot open /srv/data/lake.duckdb")] * 3)
    sent: list[Event] = []
    for day in (21, 22, 23):
        run_screen_alerts(state, as_of=date(2026, 9, day), run=runner, publish=sent.append, now=NOW)
    error = state.sql("SELECT last_error FROM screen_alerts")[0]["last_error"]
    assert error == "Stonks could not run this screen because of a problem on our side."
    assert len(sent) == 1 and "/srv" not in sent[0].body and error.rstrip(".") in sent[0].body


def test_an_alert_the_run_had_no_time_for_is_not_a_failure(state, owner):
    _screen(state, owner)
    for _ in range(4):
        run_screen_alerts(
            state,
            as_of=MONDAY,
            run=Runner([]),
            publish=lambda e: None,
            now=NOW,
            run_seconds=1,
            monotonic=_Ticking(),
        )
    row = state.sql("SELECT failures, last_run_at FROM screen_alerts")[0]
    assert row["failures"] == 0 and row["last_run_at"] is None


class _Ticking:
    """Each call is 10 s later, so the budget is spent before the first screen."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 10.0
        return self.now


def test_alerts_of_a_person_whose_role_cannot_manage_alerts_stop(state, owner):
    _screen(state, owner)
    assert len(load_alerts(state)) == 1
    state.execute("UPDATE users SET role = 'viewer' WHERE id = ?", [owner])
    assert load_alerts(state) == []
