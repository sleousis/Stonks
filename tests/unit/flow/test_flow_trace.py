"""Why did it buy this? The day view and the path to a decision
(REQ-FLOW-TRACE-1 to -5)."""

from __future__ import annotations

import time
from typing import Any

import pandas as pd
import pytest

from stonks.strategies.flow.trace import number
from stonks.strategies.flow.values import SeriesCache, ValuesRequest, block_values
from stonks.strategies.rules.sample import synthetic_bars
from stonks.strategies.rules.series import NameBars
from tests.unit.flow.kit import block, dip


def _names(n: int = 20, bars: int = 760) -> list[NameBars]:
    return [
        NameBars.of(f"N{i:02d}.US", synthetic_bars(bars, seed=i + 1, start="2022-01-03"))
        for i in range(n)
    ]


NAMES = _names()
CACHE = SeriesCache()


def _values(
    doc: dict[str, Any] | None = None,
    *,
    ticker: str = "N00.US",
    day: str | None = None,
    names: list[NameBars] | None = None,
    cache: SeriesCache | None = None,
    later: bool = False,
) -> dict[str, Any]:
    request = ValuesRequest(
        doc if doc is not None else dip(),
        names if names is not None else NAMES,
        ticker,
        day=day,
        later=later,
    )
    return block_values(request, cache=cache if cache is not None else CACHE)


def _block(answer: dict[str, Any], block_id: str) -> dict[str, Any]:
    return next(b for b in answer["blocks"] if b["id"] == block_id)


def _day(i: int) -> str:
    """The day of bar ``i`` of the first name."""
    return pd.Timestamp(NAMES[0].timestamps[i]).date().isoformat()


def _buys() -> dict[str, Any]:
    """The dip with only its RSI row: the synthetic bars never have RSI under
    30 above the average, so the full dip never buys on them."""
    doc = dip()
    block(doc, "buy")["set"] = {"all": [["a", "<", 30]]}
    return doc


BUYS = _buys()


def _a_buy() -> tuple[str, str]:
    """A day and a name the replay bought on it."""
    for i in range(len(NAMES[0]) - 1, 560, -1):
        hold = _block(_values(BUYS, day=_day(i)), "hold")["holdings"]
        if hold["bought"]:
            return _day(i), hold["bought"][0]
    raise AssertionError("no buy in the synthetic bars")


# ---- REQ-FLOW-TRACE-1: one name, one day, every block ----------------------------------


def test_values_on_a_day_are_the_values_of_the_bars_cut_at_that_day() -> None:
    """Later bars change no value: a step to a day reads the same as if the
    lake ended there (P12, REQ-FLOW-TRACE-5)."""
    day = _day(640)
    stepped = _values(day=day)
    cut = [b.upto(b.count_upto(day)) for b in NAMES]
    alone = _values(names=cut, cache=SeriesCache())
    assert stepped["day"] == alone["day"] == day
    assert stepped["days"] == alone["days"]
    for mine, theirs in zip(stepped["blocks"], alone["blocks"], strict=True):
        assert mine.get("value") == theirs.get("value"), mine["id"]
        assert mine.get("chart") == theirs.get("chart"), mine["id"]
        assert mine.get("holdings") == theirs.get("holdings"), mine["id"]


def test_every_block_has_its_value_for_the_name_and_day_picked() -> None:
    answer = _values(ticker="N03.US", day=_day(600))
    assert answer["ticker"] == "N03.US" and answer["day"] == _day(600)
    assert all(b["reason"] is None or b["reason"] == "warming_up" for b in answer["blocks"])
    assert isinstance(_block(answer, "rsi")["value"], float)


def test_the_price_line_stops_at_the_day_until_what_happened_next_is_asked() -> None:
    day = _day(600)
    answer = _values(day=day)
    assert len(answer["prices"]) == len(answer["days"])
    assert answer["later"] is None
    shown = _values(day=day, later=True)
    assert shown["prices"] == answer["prices"]
    later = shown["later"]
    assert later["days"] and all(d > day for d in later["days"])
    assert len(later["days"]) == len(later["prices"]) == len(NAMES[0]) - 601


# ---- REQ-FLOW-TRACE-2: why did it buy this? ----------------------------------------------


def test_a_buy_says_why_in_one_sentence_with_the_real_numbers() -> None:
    day, ticker = _a_buy()
    answer = _values(BUYS, day=day, ticker=ticker)
    trace = answer["trace"]
    assert trace["decision"] == "bought"
    rsi = number(_block(answer, "rsi")["value"])
    assert trace["sentence"]["en"].startswith(f"Bought because RSI was {rsi.en}, under your limit")
    assert "of 30" in trace["sentence"]["en"]
    assert "candidate" in trace["sentence"]["en"] and "free place" in trace["sentence"]["en"]
    assert trace["sentence"]["el"].startswith(f"Αγοράστηκε επειδή το RSI ήταν {rsi.el}")


def test_the_path_runs_from_the_names_to_the_result_in_order() -> None:
    day, ticker = _a_buy()
    trace = _values(BUYS, day=day, ticker=ticker)["trace"]
    path = trace["path"]
    assert path[0] == "names"
    assert path.index("rsi") < path.index("buy") < path.index("hold") < path.index("size")
    assert path.index("avg") < path.index("buy") and path.index("close") < path.index("buy")
    assert "sell" not in path
    assert [s["id"] for s in trace["steps"]] == path
    by_id = {s["id"]: s for s in trace["steps"]}
    assert by_id["buy"]["said"] == "yes"
    assert by_id["rsi"]["text"]["en"].startswith("RSI was ")
    assert by_id["buy"]["text"]["en"].endswith("It said yes.")
    assert by_id["hold"]["text"]["en"].startswith("It was ")


# ---- REQ-FLOW-TRACE-3: why did it not buy this? ------------------------------------------


def test_not_bought_names_the_first_block_that_said_no() -> None:
    for i in range(len(NAMES[0]) - 1, 560, -1):
        answer = _values(day=_day(i))
        rsi = _block(answer, "rsi")["value"]
        if rsi is not None and rsi >= 30:
            break
    trace = answer["trace"]
    assert trace["decision"] in ("not_bought", "held")
    if trace["decision"] == "not_bought":
        assert trace["first_no"] == "buy"
        assert trace["sentence"]["en"].startswith("Not bought because RSI was")
        assert "not under your limit of 30" in trace["sentence"]["en"]


def test_a_full_book_says_the_places_were_full() -> None:
    doc = dip()
    block(doc, "buy")["set"] = {"all": [["a", "<", 101]]}  # every name says buy
    block(doc, "hold")["set"] = {"prefer": "low", "most": 1}
    answer = _values(doc, day=_day(700))
    hold = _block(answer, "hold")["holdings"]
    waiting = hold["waiting"]
    if not waiting:
        pytest.skip("no name waited on this day")
    trace = _values(doc, day=_day(700), ticker=waiting[0])["trace"]
    assert trace["decision"] == "waiting"
    assert trace["sentence"]["en"].startswith("Not bought because the places were full.")


def test_the_block_that_stopped_every_name_is_marked() -> None:
    doc = dip()
    block(doc, "buy")["set"] = {"all": [["a", "<", 1], ["b", ">", "c"]]}
    answer = _values(doc)
    stopped = answer["stopped_by"]
    assert stopped["id"] == "buy"
    assert "never said yes for any of these 20 stocks" in stopped["text"]["en"]
    assert "RSI never went under your limit of 1." in stopped["text"]["en"]
    assert _values(BUYS)["stopped_by"] is None


# ---- REQ-FLOW-TRACE-4: the day before, the day after, the next signal ---------------------


def test_the_next_and_previous_signal_are_days_the_name_says_buy() -> None:
    day = _day(620)
    answer = _values(day=day, ticker="N01.US")
    after, before = answer["next_signal"], answer["previous_signal"]
    assert after is None or after > day
    assert before is None or before < day
    for found in (after, before):
        if found is not None:
            then = _values(day=found, ticker="N01.US")
            assert _block(then, "buy")["value"] is True
            assert then["summary"]["ticker_says_buy"] is True


def test_a_step_of_one_day_reads_the_kept_series() -> None:
    """REQ-FLOW-TRACE-4 on synthetic data: the bar is 300 ms at p95 on the
    reference PC. CI machines are slower and shared, so this only guards
    against a large regression, and against a step working out every measure
    again."""
    cache = SeriesCache()
    _values(day=_day(650), cache=cache)
    took = []
    for i in range(651, 661):
        started = time.perf_counter()
        answer = _values(day=_day(i), cache=cache)
        took.append(time.perf_counter() - started)
        assert answer["worked_out"] == []
    assert max(took) < 3.0, took


def test_numbers_read_the_same_in_both_languages() -> None:
    assert number(27.43).en == "27.4" and number(27.43).el == "27,4"
    assert number(152.31).en == "152.3"
    assert number(12345.6).en == "12,346" and number(12345.6).el == "12.346"
    assert number(0.01234).en == "0.0123" and number(0.01234).el == "0,0123"
    assert number(10.0).en == "10" and number(30).el == "30"


def test_the_last_step_says_what_the_strategy_holds_on_the_day() -> None:
    """The path ends on Holdings with a sentence, never the block's bare name."""
    day, ticker = _a_buy()
    answer = _values(BUYS, day=day, ticker=ticker)
    held = _block(answer, "hold")["holdings"]
    steps = {s["id"]: s["text"] for s in answer["trace"]["steps"]}
    last = steps["out"]
    assert last["en"] == (
        f"{ticker} is one of the {len(held['held'])} stocks it would hold,"
        f" out of {held['places']} places."
    )
    assert ticker in last["el"] and "θέσεις" in last["el"]

    # A name that is not held says so, with how full the places are.
    other = next(n.ticker for n in NAMES if n.ticker not in held["held"])
    steps = {s["id"]: s["text"] for s in _values(BUYS, day=day, ticker=other)["trace"]["steps"]}
    assert steps["out"]["en"].startswith(f"{other} is not held.")
