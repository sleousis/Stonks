"""Calendar-aware triggers (roadmap 12.2): fire times in UTC, DST-safe."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest

from stonks.scheduling.triggers import DailyTrigger, Fire, IntervalTrigger, SessionTrigger


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


# ---- session trigger ---------------------------------------------------------------


def test_after_close_fires_on_trading_days_only():
    trig = SessionTrigger("XNYS", anchor="close", offset=timedelta(minutes=30))
    fires = trig.fires_between(_utc(2026, 11, 24), _utc(2026, 11, 30, 23))
    assert [f.as_of for f in fires] == [
        date(2026, 11, 24),
        date(2026, 11, 25),
        # 26th is Thanksgiving; 27th closes early at 18:00 UTC
        date(2026, 11, 27),
        date(2026, 11, 30),
    ]
    assert fires[2].scheduled_for == _utc(2026, 11, 27, 18, 30)
    assert fires[0].scheduled_for == _utc(2026, 11, 24, 21, 30)  # EST
    assert fires[0].key == "2026-11-24"


def test_after_close_tracks_us_dst():
    trig = SessionTrigger("XNYS", offset=timedelta(minutes=30))
    # Friday before the switch (EST) and Monday after (EDT).
    assert trig.next_fire(_utc(2026, 3, 6)).scheduled_for == _utc(2026, 3, 6, 21, 30)
    assert trig.next_fire(_utc(2026, 3, 7)).scheduled_for == _utc(2026, 3, 9, 20, 30)
    # Autumn: last EDT Friday, then the first EST Monday.
    assert trig.next_fire(_utc(2026, 10, 30)).scheduled_for == _utc(2026, 10, 30, 20, 30)
    assert trig.next_fire(_utc(2026, 10, 31)).scheduled_for == _utc(2026, 11, 2, 21, 30)


def test_window_bounds_are_start_exclusive_end_inclusive():
    trig = SessionTrigger("XNYS", offset=timedelta(minutes=30))
    at = _utc(2026, 9, 25, 20, 30)
    assert trig.fires_between(at, at + timedelta(hours=1)) == []
    assert [f.scheduled_for for f in trig.fires_between(at - timedelta(seconds=1), at)] == [at]


def test_next_fire_is_strictly_after():
    trig = SessionTrigger("XNYS", offset=timedelta(minutes=30))
    at = _utc(2026, 9, 25, 20, 30)
    assert trig.next_fire(at - timedelta(seconds=1)).scheduled_for == at
    assert trig.next_fire(at).scheduled_for == _utc(2026, 9, 28, 20, 30)


def test_offset_past_midnight_keeps_session_date():
    # Tokyo-style: an offset that lands on the next UTC day still belongs
    # to the session it follows.
    trig = SessionTrigger("XNYS", offset=timedelta(hours=5))
    fire = trig.next_fire(_utc(2026, 9, 25, 12))
    assert fire.scheduled_for == _utc(2026, 9, 26, 1)
    assert fire.as_of == date(2026, 9, 25)


def test_open_anchor_with_negative_offset():
    trig = SessionTrigger("XNYS", anchor="open", offset=timedelta(minutes=-15))
    assert trig.next_fire(_utc(2026, 9, 25, 12)).scheduled_for == _utc(2026, 9, 25, 13, 15)


def test_out_of_range_calendar_returns_none():
    trig = SessionTrigger("XNYS")
    assert trig.next_fire(_utc(2090, 1, 1)) is None
    assert trig.fires_between(_utc(2090, 1, 1), _utc(2090, 1, 5)) == []


# ---- daily trigger ------------------------------------------------------------------


def test_daily_local_time_across_dst():
    trig = DailyTrigger(time(18, 0), tz="America/New_York")
    assert trig.next_fire(_utc(2026, 3, 7)).scheduled_for == _utc(2026, 3, 7, 23)
    # 2026-03-08 is the switch day (EDT from 02:00): 18:00 EDT = 22:00 UTC.
    assert trig.next_fire(_utc(2026, 3, 8)).scheduled_for == _utc(2026, 3, 8, 22)


def test_daily_nonexistent_and_ambiguous_local_times_fire_once():
    spring = DailyTrigger(time(2, 30), tz="America/New_York")
    fires = spring.fires_between(_utc(2026, 3, 7, 12), _utc(2026, 3, 9, 12))
    assert [f.as_of for f in fires] == [date(2026, 3, 8), date(2026, 3, 9)]
    autumn = DailyTrigger(time(1, 30), tz="America/New_York")
    fires = autumn.fires_between(_utc(2026, 10, 31, 12), _utc(2026, 11, 2, 12))
    assert [f.as_of for f in fires] == [date(2026, 11, 1), date(2026, 11, 2)]
    # Ambiguous 01:30 resolves to the first (EDT) occurrence.
    assert fires[0].scheduled_for == _utc(2026, 11, 1, 5, 30)


def test_daily_weekdays_and_calendar_filter():
    weekdays = DailyTrigger(time(22, 0), weekdays=frozenset(range(5)))
    fires = weekdays.fires_between(_utc(2026, 9, 25), _utc(2026, 9, 29))
    assert [f.as_of for f in fires] == [date(2026, 9, 25), date(2026, 9, 28)]
    trading = DailyTrigger(time(22, 0), calendar="XNYS")
    fires = trading.fires_between(_utc(2026, 11, 25), _utc(2026, 11, 28))
    assert [f.as_of for f in fires] == [date(2026, 11, 25), date(2026, 11, 27)]


def test_daily_rejects_unknown_timezone():
    with pytest.raises(ValueError, match="timezone"):
        DailyTrigger(time(1, 0), tz="Mars/Olympus")


# ---- interval trigger -------------------------------------------------------------


def test_interval_is_anchored_not_drifting():
    trig = IntervalTrigger(timedelta(hours=4))
    fire = trig.next_fire(_utc(2026, 9, 25, 5, 17))
    assert fire == Fire(_utc(2026, 9, 25, 8), date(2026, 9, 25), "2026-09-25T08:00:00+00:00")
    fires = trig.fires_between(_utc(2026, 9, 25, 8), _utc(2026, 9, 25, 16))
    assert [f.scheduled_for.hour for f in fires] == [12, 16]


@pytest.mark.parametrize(
    "trigger",
    [
        IntervalTrigger(timedelta(minutes=1)),
        IntervalTrigger(timedelta(hours=4)),
        SessionTrigger("XNYS", offset=timedelta(minutes=30)),
        DailyTrigger(time(6, 0)),
        DailyTrigger(time(22, 0), weekdays=frozenset({4}), calendar="XNYS"),
    ],
    ids=["every minute", "every 4 hours", "session", "daily", "fridays"],
)
def test_the_next_fire_does_not_list_the_ones_after_it(trigger, monkeypatch):
    """Every page asks for the next run of every job (``GET /api/schedule``),
    so it must not build the 86,400 fires a job of every minute has in 60 days."""
    now = _utc(2026, 9, 25, 5, 17)
    expected = trigger.fires_between(now, now + timedelta(days=60))[0]
    built: list[Fire] = []

    def counted(*args):
        built.append(Fire(*args))
        return built[-1]

    monkeypatch.setattr("stonks.scheduling.triggers.Fire", counted)
    assert trigger.next_fire(now) == expected
    assert len(built) <= 10


def test_the_next_fire_is_found_past_a_long_closure():
    # Golden Week 2019: Tokyo closed from 27 April to 6 May.
    trig = SessionTrigger("XTKS", anchor="open")
    assert trig.next_fire(_utc(2019, 4, 26, 12)).as_of == date(2019, 5, 7)


def test_interval_next_fire_is_strictly_after_and_within_the_look_ahead():
    trig = IntervalTrigger(timedelta(minutes=1))
    at = _utc(2026, 9, 25, 8)
    assert trig.next_fire(at).scheduled_for == at + timedelta(minutes=1)
    assert trig.next_fire(at - timedelta(microseconds=1)).scheduled_for == at
    # A grid of 90 days whose next point is over 60 days away.
    assert IntervalTrigger(timedelta(days=90)).next_fire(_utc(1970, 1, 2)) is None


def test_interval_must_be_positive():
    with pytest.raises(ValueError):
        IntervalTrigger(timedelta(0))


def test_describe():
    assert "XNYS" in SessionTrigger("XNYS", offset=timedelta(minutes=30)).describe()
    assert "every" in IntervalTrigger(timedelta(minutes=5)).describe()


@pytest.mark.parametrize(
    ("trigger", "text"),
    [
        (
            SessionTrigger("XNYS", offset=timedelta(minutes=45)),
            "45 minutes after the New York market closes, on trading days",
        ),
        (
            SessionTrigger("XNYS", anchor="open", offset=timedelta(minutes=-30)),
            "30 minutes before the New York market opens, on trading days",
        ),
        (
            SessionTrigger("XLON", anchor="close"),
            "When the London market closes, on trading days",
        ),
        (
            SessionTrigger("XNYS", offset=timedelta(hours=2)),
            "2 hours after the New York market closes, on trading days",
        ),
        (
            SessionTrigger("XNYS", offset=timedelta(minutes=1)),
            "1 minute after the New York market closes, on trading days",
        ),
        (DailyTrigger(time(6, 0)), "Every day at 06:00 UTC"),
        (
            DailyTrigger(time(7, 30), tz="Europe/London", calendar="XLON"),
            "Every London trading day at 07:30 Europe/London",
        ),
        (
            DailyTrigger(time(9, 0), weekdays=frozenset({0, 4})),
            "Mondays and Fridays at 09:00 UTC",
        ),
        (DailyTrigger(time(9, 0), weekdays=frozenset({5})), "Saturdays at 09:00 UTC"),
        (IntervalTrigger(timedelta(minutes=5)), "Every 5 minutes"),
        (IntervalTrigger(timedelta(hours=1)), "Every hour"),
        (IntervalTrigger(timedelta(hours=6)), "Every 6 hours"),
        (IntervalTrigger(timedelta(seconds=90)), "Every 90 seconds"),
    ],
)
def test_plain_english_says_when_a_job_runs(trigger, text):
    assert trigger.plain() == text
    assert ";" not in text and "+" not in text


def test_an_unknown_calendar_keeps_its_code():
    assert SessionTrigger("XHKG").plain().startswith("When the XHKG market closes")


def test_last_fire_at_or_before():
    lookback = timedelta(days=8)
    session = SessionTrigger("XNYS", offset=timedelta(minutes=30))
    # Saturday: the latest fire is Friday's.
    last = session.last_fire_at_or_before(_utc(2026, 9, 26, 12), lookback)
    assert last.scheduled_for == _utc(2026, 9, 25, 20, 30)
    at = _utc(2026, 9, 25, 20, 30)
    assert session.last_fire_at_or_before(at, lookback).scheduled_for == at
    interval = IntervalTrigger(timedelta(hours=4))
    assert interval.last_fire_at_or_before(_utc(2026, 9, 25, 9), lookback).scheduled_for == _utc(
        2026, 9, 25, 8
    )
    assert interval.last_fire_at_or_before(_utc(2026, 9, 25, 8), lookback).scheduled_for == _utc(
        2026, 9, 25, 8
    )
    assert interval.last_fire_at_or_before(_utc(2026, 9, 25, 9), timedelta(minutes=30)) is None


@pytest.mark.parametrize(
    "trigger",
    [
        IntervalTrigger(timedelta(minutes=1)),
        IntervalTrigger(timedelta(minutes=7)),
        IntervalTrigger(timedelta(days=45)),
        IntervalTrigger(timedelta(days=400)),
        DailyTrigger(time(3, 30), tz="Europe/Berlin", weekdays=frozenset({5})),
        DailyTrigger(time(18), tz="America/New_York", calendar="XNYS"),
        SessionTrigger("XNYS", "close", timedelta(minutes=30)),
    ],
    ids=lambda t: t.describe(),
)
@pytest.mark.parametrize(
    "after",
    [
        datetime(2025, 7, 3, 20, 0, tzinfo=UTC),  # into a long weekend
        datetime(2025, 3, 8, 23, 59, 30, tzinfo=UTC),  # the US clock change
        datetime(2025, 5, 1, 0, 0, tzinfo=UTC),  # exactly on the grid
    ],
)
def test_next_fire_is_the_first_of_the_next_sixty_days(trigger, after) -> None:
    fires = trigger.fires_between(after, after + timedelta(days=60))
    assert trigger.next_fire(after) == (fires[0] if fires else None)


def test_next_fire_does_not_list_sixty_days_of_a_minute_job(monkeypatch) -> None:
    """Today's first screen reads the schedule. A one-minute job listed 86,400
    fires for one answer, and a busy server then skipped the read."""
    asked: list[timedelta] = []
    real = IntervalTrigger.fires_between

    def spy(self, start, end):
        asked.append(end - start)
        return real(self, start, end)

    monkeypatch.setattr(IntervalTrigger, "fires_between", spy)
    assert IntervalTrigger(timedelta(minutes=1)).next_fire(datetime(2025, 5, 1, tzinfo=UTC))
    assert all(window <= timedelta(days=7) for window in asked)
