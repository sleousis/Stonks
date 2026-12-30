"""What Today says about a person's markets (REQ-UX-TODAY-12 to 15): what
moved and the dated facts around it, which exchanges are open, the index
charts and the headlines. Pure functions, no lake."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest
from pydantic import ValidationError

from stonks.calendars.models import DividendEvent, EarningsEvent, FilingEvent, NewsItem
from stonks.config import Settings
from stonks.scheduling.calendar import get_calendar
from stonks.today.exchanges import exchange_state, exchange_states
from stonks.today.headlines import headlines, https_link, plain
from stonks.today.indices import index_lines, wanted_indices
from stonks.today.moves import Move, measure_moves, move_reasons, move_window, recent_moves
from stonks.today.settings import IndexSpec, TodaySettings

XNYS = get_calendar("XNYS")


def _closes(**series: list[tuple[str, float]]) -> pd.DataFrame:
    rows = [
        {"ticker": t.replace("_", "."), "date": date.fromisoformat(d), "close": c, "volume": 1.0}
        for t, points in series.items()
        for d, c in points
    ]
    return pd.DataFrame(rows, columns=["ticker", "date", "close", "volume"])


# ---- moves -----------------------------------------------------------------------


def test_a_move_compares_the_last_two_closes_and_says_what_is_usual():
    frame = _closes(
        UP_US=[
            ("2026-12-14", 100.0),
            ("2026-12-15", 101.0),
            ("2026-12-16", 99.99),
            ("2026-12-17", 100.9899),
            ("2026-12-18", 99.980001),
            ("2026-12-21", 98.98020099),
            ("2026-12-22", 108.878221089),
        ]
    )
    move = measure_moves(frame, usual_days=20)["UP.US"]
    assert (move.previous_day, move.day) == (date(2026, 12, 21), date(2026, 12, 22))
    assert move.last == pytest.approx(108.878221089)
    assert move.change == pytest.approx(0.10)
    # the days before the move, never the move itself
    assert move.usual == pytest.approx(0.01)


def test_the_usual_day_needs_a_few_days_and_only_reads_the_last_ones():
    # Four changes before the move are too few to call anything usual.
    week = [(f"2026-12-{d}", 10.0 + d % 2) for d in (14, 15, 16, 17, 18, 21, 22)]
    assert measure_moves(_closes(A_US=week[1:]), usual_days=20)["A.US"].usual is None
    assert measure_moves(_closes(A_US=week), usual_days=20)["A.US"].usual is not None
    days = [date(2026, 11, 2) + timedelta(days=i) for i in range(30)]
    wild_then_calm = [100.0 * (1.5 if i % 2 else 1.0) for i in range(10)] + [100.0] * 20
    frame = _closes(B_US=[(d.isoformat(), c) for d, c in zip(days, wild_then_calm, strict=True)])
    assert measure_moves(frame, usual_days=5)["B.US"].usual == pytest.approx(0.0)


def test_unusable_closes_are_left_out():
    frame = _closes(
        ONE_US=[("2026-12-21", 10.0)],
        ZERO_US=[("2026-12-18", 0.0), ("2026-12-21", 10.0)],
        NAN_US=[("2026-12-17", 10.0), ("2026-12-18", float("nan")), ("2026-12-21", 11.0)],
    )
    got = measure_moves(frame, usual_days=20)
    assert set(got) == {"NAN.US"}
    assert got["NAN.US"].previous_day == date(2026, 12, 17)
    assert measure_moves(_closes(), usual_days=20) == {}


def _move(ticker: str = "UP.US", day: date = date(2026, 12, 21), **over) -> Move:
    values = {
        "ticker": ticker,
        "previous_day": day - timedelta(days=3),
        "day": day,
        "last": 10.0,
        "change": 0.05,
        "usual": 0.01,
    }
    return Move(**{**values, **over})


def test_a_price_that_stopped_is_never_called_todays_move():
    fresh, old = _move("UP.US"), _move("OLD.US", day=date(2026, 11, 2))
    recent = recent_moves({"UP.US": fresh, "OLD.US": old}, max_gap_days=7)
    assert recent == {"UP.US": fresh}
    assert recent_moves({}, max_gap_days=7) == {}


def test_two_closes_with_a_hole_between_them_are_no_move():
    """A month of missing prices is not what the instrument did in a day."""
    day = date(2026, 12, 21)
    hole = _move("HOLE.US", previous_day=day - timedelta(days=30))
    new_year = _move("LUNAR.SHG", previous_day=day - timedelta(days=11))
    recent = recent_moves({"HOLE.US": hole, "LUNAR.SHG": new_year}, max_gap_days=7)
    assert set(recent) == {"LUNAR.SHG"}


def test_the_most_unusual_move_comes_first_not_the_biggest_percent():
    from stonks.today.moves import unusualness

    coin = _move("BTC-USD.CC", change=-0.04, usual=0.04)  # its usual day
    bond = _move("TLT.US", change=-0.012, usual=0.004)  # three usual days
    fresh = _move("NEW.US", change=0.03, usual=None)  # too few days to compare
    cash = _move("SGOV.US", change=0.0004, usual=0.0001)  # four times nothing
    order = sorted([cash, coin, fresh, bond], key=unusualness, reverse=True)
    assert [m.ticker for m in order] == ["TLT.US", "NEW.US", "BTC-USD.CC", "SGOV.US"]


# ---- the dated facts around a move -------------------------------------------------


def test_the_window_runs_from_one_close_to_the_next():
    after, until = move_window(_move(), XNYS)
    assert after == datetime(2026, 12, 18, 21, tzinfo=UTC)
    assert until == datetime(2026, 12, 21, 21, tzinfo=UTC)
    # without a calendar: the whole days after the previous one
    after, until = move_window(_move(), None)
    assert after == datetime(2026, 12, 19, tzinfo=UTC)
    assert until == datetime(2026, 12, 22, tzinfo=UTC)


def _earnings(day: date, timing=None, surprise: float | None = None) -> EarningsEvent:
    return EarningsEvent(
        ticker="UP.US",
        period_end=date(2026, 9, 30),
        report_date=day,
        before_after_market=timing,
        surprise_percent=surprise,
    )


def _reasons(move: Move | None = None, **kw):
    move = move or _move()
    after, until = move_window(move, XNYS)
    return move_reasons(move, after=after, until=until, **kw)


@pytest.mark.parametrize(
    ("day", "timing", "counts"),
    [
        (date(2026, 12, 18), "after", True),  # after the previous close
        (date(2026, 12, 18), "before", False),  # already in the previous close
        (date(2026, 12, 18), "during", False),
        (date(2026, 12, 18), None, True),  # unknown time on the edge: a dated fact, shown
        (date(2026, 12, 20), "after", True),  # the weekend between
        (date(2026, 12, 21), "before", True),
        (date(2026, 12, 21), None, True),
        (date(2026, 12, 21), "after", False),  # comes after this move
        (date(2026, 12, 22), "before", False),
        (date(2026, 12, 17), "after", False),
    ],
)
def test_earnings_count_only_when_they_were_out_between_the_two_closes(day, timing, counts):
    got = _reasons(earnings=[_earnings(day, timing)])
    assert [r.kind for r in got] == (["earnings"] if counts else [])


def test_reasons_carry_their_facts_and_come_in_order():
    got = _reasons(
        earnings=[_earnings(date(2026, 12, 21), "before", surprise=12.5)],
        dividends=[
            DividendEvent(ticker="UP.US", ex_date=date(2026, 12, 21), amount=0.25, currency="USD"),
            DividendEvent(ticker="UP.US", ex_date=date(2026, 12, 18), amount=9.0),
        ],
        filings=[
            FilingEvent(
                ticker="UP.US",
                form="8-K",
                accepted_at=datetime(2026, 12, 21, 13, tzinfo=UTC),
                items=["5.02"],
                item_names=["Departure of directors or officers"],
                url="https://www.sec.gov/x",
            )
        ],
        news=[_news("Up beats", at=datetime(2026, 12, 21, 12, tzinfo=UTC))],
    )
    assert [r.kind for r in got] == ["earnings", "filing", "dividend", "news"]
    earnings, filing, dividend, news = got
    assert (earnings.day, earnings.timing, earnings.surprise_percent) == (
        date(2026, 12, 21),
        "before",
        12.5,
    )
    assert filing.items == ["Departure of directors or officers"]
    assert (dividend.amount, dividend.currency) == (0.25, "USD")
    assert (news.title, news.source_name) == ("Up beats", "Wire")


def test_a_report_counts_as_out_only_once_its_result_is_stored():
    """The calendar also holds the day a report was planned for. Without a
    result nobody knows it came out, so it is never called out."""
    planned = _earnings(date(2026, 12, 21), "before")
    out = planned.model_copy(update={"eps_actual": 1.2})
    assert [r.reported for r in _reasons(earnings=[planned])] == [False]
    assert [r.reported for r in _reasons(earnings=[out])] == [True]
    # a surprise needs a result too
    beat = planned.model_copy(update={"surprise_percent": 4.0})
    assert [r.reported for r in _reasons(earnings=[beat])] == [True]


def test_an_estimated_report_date_without_a_result_is_no_fact():
    """The vendor guessed that day. Nothing says a report came near it."""
    guess = _earnings(date(2026, 12, 21), "before").model_copy(update={"date_status": "estimated"})
    assert _reasons(earnings=[guess]) == []
    out = guess.model_copy(update={"eps_actual": 1.2})
    assert [r.reported for r in _reasons(earnings=[out])] == [True]
    confirmed = guess.model_copy(update={"date_status": "confirmed"})
    assert [r.reported for r in _reasons(earnings=[confirmed])] == [False]


def test_a_filing_time_without_an_offset_is_utc():
    """The lake keeps the acceptance time as naive UTC."""
    filing = FilingEvent(
        ticker="UP.US", form="8-K", accepted_at=datetime(2026, 12, 21, 13), items=["5.02"]
    )
    (got,) = _reasons(filings=[filing])
    assert (got.kind, got.at) == ("filing", datetime(2026, 12, 21, 13, tzinfo=UTC))


def test_the_results_filing_is_not_said_twice_next_to_earnings():
    filing = FilingEvent(
        ticker="UP.US",
        form="8-K",
        accepted_at=datetime(2026, 12, 21, 13, tzinfo=UTC),
        items=["2.02", "9.01"],
        item_names=["Results of operations", "Financial statements and exhibits"],
    )
    earnings = [_earnings(date(2026, 12, 21), "before")]
    assert [r.kind for r in _reasons(filings=[filing], earnings=earnings)] == ["earnings"]
    assert [r.kind for r in _reasons(filings=[filing])] == ["filing"]


def test_a_headline_from_after_the_close_is_not_offered_as_a_reason():
    late = _news("What happened today", at=datetime(2026, 12, 21, 21, 30, tzinfo=UTC))
    early = _news("Before the previous close", at=datetime(2026, 12, 18, 20, tzinfo=UTC))
    assert _reasons(news=[late, early]) == []


# ---- exchanges ---------------------------------------------------------------------


def test_an_open_exchange_says_when_it_closes_and_opens_again():
    state = exchange_state(XNYS, datetime(2026, 12, 21, 15, tzinfo=UTC))
    assert state is not None
    assert state.is_open and not state.always_open
    assert state.closes_at == datetime(2026, 12, 21, 21, tzinfo=UTC)
    assert state.opens_at == datetime(2026, 12, 22, 14, 30, tzinfo=UTC)
    assert (state.early_close, state.holiday) == (False, False)
    assert state.time_zone == "America/New_York"


def test_an_early_close_and_a_holiday_are_said():
    eve = exchange_state(XNYS, datetime(2026, 12, 24, 15, tzinfo=UTC))
    assert eve is not None
    assert eve.is_open and eve.early_close
    assert eve.closes_at == datetime(2026, 12, 24, 18, tzinfo=UTC)
    christmas = exchange_state(XNYS, datetime(2026, 12, 25, 15, tzinfo=UTC))
    assert christmas is not None
    assert not christmas.is_open and christmas.holiday
    assert christmas.opens_at == datetime(2026, 12, 28, 14, 30, tzinfo=UTC)
    saturday = exchange_state(XNYS, datetime(2026, 12, 26, 15, tzinfo=UTC))
    assert saturday is not None
    assert not saturday.is_open and not saturday.holiday


def test_the_early_close_belongs_to_the_session_shown():
    before_the_eve = exchange_state(XNYS, datetime(2026, 12, 24, 10, tzinfo=UTC))
    assert before_the_eve is not None
    assert not before_the_eve.is_open and before_the_eve.early_close
    evening = exchange_state(XNYS, datetime(2026, 12, 24, 22, tzinfo=UTC))
    assert evening is not None and not evening.early_close


def test_a_market_that_never_closes_has_no_times():
    crypto = exchange_state(get_calendar("24/7"), datetime(2026, 12, 25, 3, tzinfo=UTC))
    assert crypto is not None
    assert crypto.is_open and crypto.always_open
    assert crypto.opens_at is None and crypto.closes_at is None


def test_back_to_back_sessions_are_one_stretch():
    """Currencies trade Monday to Friday around the clock: midnight is not a close."""
    fx = exchange_state(get_calendar("24/5"), datetime(2026, 12, 15, 12, tzinfo=UTC))
    assert fx is not None
    assert fx.is_open and not fx.always_open and not fx.early_close
    assert fx.closes_at == datetime(2026, 12, 19, tzinfo=UTC)


def test_only_the_exchanges_a_person_uses_are_listed_most_used_first():
    now = datetime(2026, 12, 21, 15, tzinfo=UTC)
    got = exchange_states(
        ["BMW.XETRA", "AAPL.US", "MSFT.US", "BTC-USD.CC", "X.NOWHERE", "PLAIN"],
        {"BTC-USD.CC": "crypto"},
        now,
        fallback=["US", "LSE"],
        limit=6,
    )
    assert [(s.calendar, s.instruments) for s in got] == [("XNYS", 2), ("XETR", 1), ("24/7", 1)]
    assert [s.calendar for s in exchange_states([], {}, now, fallback=["US", "LSE"], limit=6)] == [
        "XNYS",
        "XLON",
    ]
    assert len(exchange_states(["A.US", "B.LSE", "C.PA"], {}, now, fallback=[], limit=2)) == 2


# ---- headlines ---------------------------------------------------------------------


def _news(title: str, ticker: str = "UP.US", at: datetime | None = None, **over) -> NewsItem:
    values = {
        "ticker": ticker,
        "published_at": at or datetime(2026, 12, 21, 12, tzinfo=UTC),
        "title": title,
        "url": "https://news.example/" + title.replace(" ", "-"),
        "source_name": "Wire",
    }
    return NewsItem(**{**values, **over})


def test_one_story_on_two_instruments_is_one_headline():
    got = headlines(
        [
            _news("Chips rally", ticker="UP.US"),
            _news("Chips rally", ticker="DOWN.US"),
            _news("Chips  RALLY", ticker="FLAT.US", url=None),
        ],
        limit=10,
        per_ticker=3,
    )
    assert [(h.title, h.tickers) for h in got] == [("Chips rally", ["UP.US", "DOWN.US", "FLAT.US"])]


def test_one_loud_company_does_not_fill_the_list():
    loud = [
        _news(f"Loud {i}", at=datetime(2026, 12, 21, 12, 59 - i, tzinfo=UTC)) for i in range(20)
    ]
    quiet = _news("Quiet", ticker="FLAT.US", at=datetime(2026, 12, 20, tzinfo=UTC))
    got = headlines([*loud, quiet], limit=4, per_ticker=2)
    assert [h.title for h in got] == ["Loud 0", "Loud 1", "Loud 2", "Quiet"]
    # newest first, whatever order they were picked in
    assert [h.published_at for h in got] == sorted((h.published_at for h in got), reverse=True)


def test_headlines_are_plain_text_and_link_only_over_https():
    got = headlines(
        [_news("  A &amp; B\u202e <b>merge</b>\n now  ", url="http://news.example/a")],
        limit=5,
        per_ticker=3,
    )
    assert got[0].title == "A & B <b>merge</b> now"
    assert got[0].url is None
    assert https_link("https://news.example/a?b=1") == "https://news.example/a?b=1"
    for bad in (
        None,
        "",
        "http://x.example",
        "javascript:alert(1)",
        "https:///nohost",
        "https://user:pass@news.example/",
        "https://[broken",
        "//news.example/a",
    ):
        assert https_link(bad) is None
    assert plain("x" * 900, 300) == "x" * 299 + "\u2026"
    assert headlines([_news("\u200e \n")], limit=5, per_ticker=3) == []


def test_a_headline_keeps_its_id_between_reads():
    one = headlines([_news("Chips rally")], limit=5, per_ticker=3)[0]
    again = headlines([_news("Other"), _news("Chips rally")], limit=5, per_ticker=3)
    assert one.id in {h.id for h in again}
    assert len({h.id for h in again}) == 2


# ---- index charts ------------------------------------------------------------------

SP = IndexSpec(name="S&P 500", exchange="US", tickers=("GSPC.INDX", "SPY.US"))
DAX = IndexSpec(name="DAX", exchange="XETRA", tickers=("GDAXI.INDX",))
FTSE = IndexSpec(name="FTSE 100", exchange="LSE", tickers=("FTSE.INDX",))


def test_index_charts_follow_the_exchanges_a_person_uses():
    assert wanted_indices([SP, FTSE, DAX], ["XETR"]) == [DAX, SP, FTSE]
    assert wanted_indices([SP, FTSE, DAX], []) == [SP, FTSE, DAX]


def test_an_index_line_uses_the_first_stored_series_and_says_when_a_fund_stands_in():
    days = [("2026-12-17", 100.0), ("2026-12-18", 110.0), ("2026-12-21", 121.0)]
    frame = _closes(SPY_US=days, FTSE_INDX=days)
    got = index_lines([SP, DAX, FTSE], frame, sessions=2, limit=3)
    assert [(i.name, i.ticker, i.stand_in) for i in got] == [
        ("S&P 500", "SPY.US", True),
        ("FTSE 100", "FTSE.INDX", False),
    ]
    assert got[0].closes == [110.0, 121.0]
    assert got[0].change_pct == pytest.approx(0.1)
    assert got[0].span_change_pct == pytest.approx(0.1)
    assert (got[0].first_day, got[0].as_of) == (date(2026, 12, 18), date(2026, 12, 21))
    assert len(index_lines([SP, FTSE], frame, sessions=60, limit=1)) == 1


def test_an_index_that_stopped_updating_gives_way_to_its_fund():
    fresh = [("2026-12-18", 610.0), ("2026-12-21", 612.0)]
    old = [("2026-11-02", 6700.0), ("2026-11-03", 6710.0)]
    frame = _closes(GSPC_INDX=old, SPY_US=fresh, FTSE_INDX=old)
    got = index_lines([SP, FTSE], frame, sessions=5, limit=3, max_gap_days=7)
    assert [(i.ticker, i.stand_in) for i in got] == [("SPY.US", True)]
    # when all of them stopped, they show with their day and the page says it is old
    got = index_lines([SP, FTSE], _closes(GSPC_INDX=old, FTSE_INDX=old), sessions=5, limit=3)
    assert [i.as_of for i in got] == [date(2026, 11, 3)] * 2


def test_an_index_chart_travels_light():
    """It rides on the first screen: six digits draw the same line."""
    frame = _closes(GSPC_INDX=[("2026-12-18", 6912.123456789), ("2026-12-21", 0.0123456789)])
    (line,) = index_lines([SP], frame, sessions=5, limit=1)
    assert line.closes == [6912.12, 0.0123457]
    assert line.last == pytest.approx(0.0123456789)


# ---- settings ----------------------------------------------------------------------


def test_the_shipped_settings_name_an_index_for_the_usual_exchanges():
    today = Settings().today
    assert isinstance(today, TodaySettings)
    assert [i.name for i in today.indices][:2] == ["S&P 500", "Nasdaq 100"]
    assert today.max_indices == 4
    with pytest.raises(ValidationError):
        TodaySettings(indices=[{"name": "X", "exchange": "US", "tickers": []}])
