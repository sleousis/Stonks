"""Why did it buy this? The day view and the path to a decision
(REQ-FLOW-TRACE-1 to -5)."""

from __future__ import annotations

import time
from typing import Any

import pandas as pd
import pytest

from stonks.strategies.flow.blocks.decide_hold import trend_sign, vix_sign
from stonks.strategies.flow.trace import apart, number
from stonks.strategies.flow.values import (
    SeriesCache,
    TradeBook,
    TradeOfTest,
    ValuesRequest,
    block_values,
)
from stonks.strategies.rules.gate import NO_FILTER, GateDays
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


def test_one_candidate_and_one_stock_held_read_as_one() -> None:
    day, ticker = _a_buy()
    alone = [n for n in NAMES if n.ticker == ticker]
    book = TradeOfTest(book=TradeBook(held=(), sold=()))
    answer = block_values(ValuesRequest(BUYS, alone, ticker, day=day, tested=book), cache=CACHE)
    trace = answer["trace"]
    assert trace["sentence"]["en"].endswith("It was the only candidate for 5 free places.")
    assert trace["sentence"]["el"].endswith("Ήταν η μόνη υποψήφια για 5 ελεύθερες θέσεις.")
    last = trace["steps"][-1]["text"]
    assert last["en"] == f"{ticker} is the only stock it would hold, out of 5 places."
    assert "μόνη μετοχή" in last["el"]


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
    n = len(held["held"])
    which = "the only stock" if n == 1 else f"one of the {n} stocks"
    assert last["en"] == f"{ticker} is {which} it would hold, out of {held['places']} places."
    assert ticker in last["el"] and "θέσεις" in last["el"]

    # A name that is not held says so, with how full the places are.
    other = next(n.ticker for n in NAMES if n.ticker not in held["held"])
    steps = {s["id"]: s["text"] for s in _values(BUYS, day=day, ticker=other)["trace"]["steps"]}
    assert steps["out"]["en"].startswith(f"{other} is not held.")


# ---- the rows that decided, under "any" and "not" ----------------------------------------


def _decided(rows: dict[str, Any], decision: str, sure: Any = None) -> dict[str, Any]:
    """An answer of the dip with ``rows`` as its buy rule whose decision is
    ``decision`` (and that ``sure`` accepts), over the synthetic names."""
    doc = dip()
    block(doc, "buy")["set"] = rows
    for ticker in ("N00.US", "N01.US", "N02.US", "N03.US"):
        for i in range(len(NAMES[0]) - 1, 560, -3):
            answer = _values(doc, day=_day(i), ticker=ticker)
            if answer["trace"]["decision"] == decision and (sure is None or sure(answer)):
                return answer
    raise AssertionError(f"no {decision} day in the synthetic bars")


def _value(answer: dict[str, Any], block_id: str) -> float:
    return _block(answer, block_id)["value"]


def test_a_row_under_not_that_passed_is_never_the_reason() -> None:
    """ "not RSI over 45" with RSI at 41 said yes: only the average said no."""
    rows = {"all": [{"not": ["a", ">", 45]}, ["b", ">", "c"]]}
    answer = _decided(rows, "not_bought", lambda a: _value(a, "rsi") < 45)
    sentence = answer["trace"]["sentence"]
    assert "RSI" not in sentence["en"] and "RSI" not in sentence["el"]
    assert sentence["en"].startswith("Not bought because the price was")


def test_a_row_under_not_that_stopped_it_is_the_reason() -> None:
    rows = {"all": [{"not": ["a", ">", 45]}, ["b", ">", "c"]]}
    over = _decided(
        rows,
        "not_bought",
        lambda a: _value(a, "rsi") > 45 and _value(a, "close") > _value(a, "avg"),
    )
    rsi = number(_value(over, "rsi"))
    assert over["trace"]["sentence"]["en"] == (
        f"Not bought because RSI was {rsi.en}, over your limit of 45."
    )


def test_a_group_that_said_yes_has_no_row_in_the_reason() -> None:
    """One yes is enough for "any", so its other row stopped nothing."""
    rows = {"all": [{"any": [["a", "<", 20], ["a", ">", 40]]}, ["b", ">", "c"]]}
    answer = _decided(rows, "not_bought", lambda a: _value(a, "rsi") > 40)
    sentence = answer["trace"]["sentence"]["en"]
    assert "RSI" not in sentence, sentence
    assert sentence.startswith("Not bought because the price was")


def test_a_buy_through_not_says_the_row_that_let_it_through() -> None:
    answer = _decided({"all": [{"not": ["a", ">", 70]}]}, "bought")
    rsi = number(_value(answer, "rsi"))
    assert answer["trace"]["sentence"]["en"].startswith(
        f"Bought because RSI was {rsi.en}, not over your limit of 70."
    )


@pytest.mark.parametrize(
    "rows",
    [
        {"all": [{"not": ["a", ">", 1]}, ["b", ">", "c"]]},  # "not" said no every day
        {"all": [{"any": [["a", "<", 1], ["a", ">", 100]]}, ["b", ">", "c"]]},
    ],
)
def test_the_stopped_words_blame_a_row_only_when_it_alone_stopped_them(
    rows: dict[str, Any],
) -> None:
    doc = dip()
    block(doc, "buy")["set"] = rows
    stopped = _values(doc)["stopped_by"]
    assert stopped["id"] == "buy"
    assert "RSI never went" not in stopped["text"]["en"]


# ---- the day a stop sells -----------------------------------------------------------------


def test_a_name_sold_by_a_stop_is_not_bought_back_the_same_day() -> None:
    """The engine skips a name it held when the day began, so a stop that
    fires while the buy rule is true sells, and never buys again at once."""
    doc = dip()
    block(doc, "buy")["set"] = {"all": [["a", "<", 101]]}  # true every day
    block(doc, "hold")["set"] = {"prefer": "low", "most": 20, "stop_loss": 0.02}
    del block(doc, "hold")["in"]["sell"]
    seen = 0
    for i in range(len(NAMES[0]) - 1, 600, -1):
        hold = _block(_values(doc, day=_day(i)), "hold")["holdings"]
        assert not set(hold["sold"]) & set(hold["bought"]), _day(i)
        if not hold["sold"]:
            continue
        seen += 1
        trace = _values(doc, day=_day(i), ticker=hold["sold"][0])["trace"]
        assert trace["decision"] == "sold"
        assert trace["sentence"]["en"].startswith("Sold by the stop after a fall of 2%")
        if seen == 3:
            return
    raise AssertionError("no stop fired in the synthetic bars")


def test_a_stop_counts_from_the_price_paid_at_the_next_open() -> None:
    """As a test and the daily run do (REQ-FLOW-BLOCK-18): a stock that opens
    10% over the close it was chosen on and falls back has lost those 10%."""
    doc = dip()
    block(doc, "buy")["set"] = {"all": [["a", "<", 101]]}  # true every day
    block(doc, "hold")["set"] = {"prefer": "low", "most": 1, "stop_loss": 0.08}
    del block(doc, "hold")["in"]["sell"]
    frame = synthetic_bars(760, seed=1, start="2022-01-03")
    high_opens = frame.assign(open=frame["close"] * 1.1, high=frame["close"] * 1.11)

    def trades(bars: pd.DataFrame) -> float:
        answer = _values(doc, names=[NameBars.of("N00.US", bars)], cache=SeriesCache())
        return _block(answer, "hold")["holdings"]["trades_per_year"]

    assert trades(frame) < 50
    assert trades(high_opens) > 200, "bought one day and stopped the next, over and over"


# ---- a trade of a test: the test's own facts ----------------------------------------------


def _tested(doc: dict[str, Any], day: str, ticker: str, tested: TradeOfTest) -> dict[str, Any]:
    request = ValuesRequest(doc, NAMES, ticker, day=day, later=True, tested=tested)
    return block_values(request, cache=CACHE)


def _waiting() -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    """A day the replay left a name waiting for a place."""
    doc = _buys()
    block(doc, "buy")["set"] = {"all": [["a", "<", 45]]}
    block(doc, "hold")["set"] = {"prefer": "low", "most": 2}
    for i in range(len(NAMES[0]) - 1, 560, -1):
        hold = _block(_values(doc, day=_day(i)), "hold")["holdings"]
        if hold["waiting"]:
            return doc, _day(i), hold["waiting"][0], hold
    raise AssertionError("no name waited in the synthetic bars")


def test_a_trade_of_a_test_was_bought_whatever_the_replay_says() -> None:
    """The replay starts with nothing held, so its places differ from the
    test's. The test bought this one, with the places it had."""
    doc, day, ticker, _ = _waiting()
    assert _values(doc, day=day, ticker=ticker)["trace"]["decision"] == "waiting"
    answer = _tested(doc, day, ticker, TradeOfTest(book=TradeBook(held=(), sold=())))
    trace = answer["trace"]
    assert trace["decision"] == "bought"
    rsi = number(_value(answer, "rsi"))
    assert trace["sentence"]["en"].startswith(f"Bought because RSI was {rsi.en}, under your limit")
    assert trace["sentence"]["en"].endswith("candidates for 2 free places.")
    hold = _block(answer, "hold")["holdings"]
    assert ticker in hold["bought"] and ticker in hold["held"]
    steps = {s["id"]: s["text"]["en"] for s in trace["steps"]}
    assert steps["out"].startswith(f"{ticker} is ") and "it would hold" in steps["out"]


def test_the_places_of_a_trade_are_the_ones_the_test_had() -> None:
    doc, day, ticker, _ = _waiting()
    others = [n.ticker for n in NAMES if n.ticker != ticker]
    kept, left = others[0], others[1]
    answer = _tested(
        doc, day, ticker, TradeOfTest(book=TradeBook(held=(kept, left), sold=(left,)), whole=False)
    )
    # One of two places was free: the test held two names and sold one that day.
    assert answer["trace"]["sentence"]["en"].endswith("It took the last free place.")
    hold = _block(answer, "hold")["holdings"]
    assert hold["held"] == sorted([kept, ticker]) and hold["sold"] == [left]


def test_a_trade_whose_book_is_not_known_says_why_and_no_places() -> None:
    doc, day, ticker, _ = _waiting()
    trace = _tested(doc, day, ticker, TradeOfTest(book=None))["trace"]
    assert trace["decision"] == "bought"
    assert "place" not in trace["sentence"]["en"] and "θέσ" not in trace["sentence"]["el"]


def test_a_trade_the_data_no_longer_supports_says_the_data_changed() -> None:
    day, ticker = _a_buy()
    doc = _buys()
    block(doc, "buy")["set"] = {"all": [["a", "<", 1]]}
    trace = _tested(doc, day, ticker, TradeOfTest(book=TradeBook(held=(), sold=())))["trace"]
    assert trace["decision"] == "bought"
    assert trace["sentence"]["en"] == (
        "The test bought it. Prices or reports changed since, and now the buy rule says no on "
        "this day."
    )


def test_a_trade_is_explained_by_the_rules_the_test_ran() -> None:
    """REQ-FLOW-TRACE-2: the real numbers of the tested run, also after an
    edit. The blocks show the rules as they are now."""
    day, ticker = _a_buy()
    now = dip()
    block(now, "buy")["set"] = {"all": [["a", "<", 5]]}
    answer = _tested(now, day, ticker, TradeOfTest(book=TradeBook(held=(), sold=()), document=BUYS))
    assert _block(answer, "buy")["value"] is False  # the rules as they are now
    trace = answer["trace"]
    assert trace["decision"] == "bought"
    assert "under your limit of 30" in trace["sentence"]["en"]
    assert {s["id"]: s["said"] for s in trace["steps"]}["buy"] == "yes"


def test_every_step_of_the_path_says_its_name() -> None:
    """A block of a tested rule may be gone from the draft, so its name comes
    with the step."""
    day, ticker = _a_buy()
    names = {s["id"]: s["name"] for s in _values(BUYS, day=day, ticker=ticker)["trace"]["steps"]}
    assert names["rsi"]["en"] == "How hard it fell or rose"
    assert all(n["en"] and n["el"] for n in names.values())


# ---- a stock outside the strategy's list -------------------------------------------------


def test_a_stock_the_strategy_cannot_choose_is_never_bought() -> None:
    """A stock of your own that is not on the list: its rule may say yes, and
    the strategy still cannot buy it (REQ-FLOW-TIME-4, REQ-FLOW-TRACE-3)."""
    day, ticker = _a_buy()
    members = frozenset(n.ticker for n in NAMES if n.ticker != ticker)
    request = ValuesRequest(BUYS, NAMES, ticker, day=day, members=members)
    answer = block_values(request, cache=CACHE)
    trace = answer["trace"]
    assert trace["decision"] == "not_member"
    assert trace["sentence"]["en"] == (
        "Not bought: this stock is not on the list the strategy chose from on this day."
    )
    assert trace["sentence"]["el"].startswith("Δεν αγοράστηκε")
    assert trace["first_no"] == "names" and trace["steps"][0]["said"] == "no"
    holdings = _block(answer, "hold")["holdings"]
    assert ticker not in holdings["held"] + holdings["bought"] + holdings["waiting"]
    # it takes no place from a stock the strategy can choose either
    without = block_values(
        ValuesRequest(BUYS, [n for n in NAMES if n.ticker in members], min(members), day=day),
        cache=CACHE,
    )
    assert holdings["held"] == _block(without, "hold")["holdings"]["held"]


# ---- the buy rule said yes and it still did not buy -----------------------------------


def test_a_sell_rule_that_says_yes_too_is_the_reason_it_did_not_buy() -> None:
    """The strategy never buys what it would sell at once. "The buy rule said
    no" is wrong there: the path shows it said yes (REQ-FLOW-TRACE-3)."""
    day, ticker = _a_buy()
    doc = _buys()
    block(doc, "sell")["set"] = {"all": [["a", "<", 40]]}
    trace = _values(doc, day=day, ticker=ticker)["trace"]
    assert trace["decision"] == "not_bought"
    en, el = trace["sentence"]["en"], trace["sentence"]["el"]
    assert en.startswith("Not bought: the buy rule said yes, and so did the sell rule, because RSI")
    assert "under your limit of 40" in en
    assert "ο κανόνας αγοράς είπε ναι" in el and "κανόνας πώλησης" in el
    said = {s["id"]: s["said"] for s in trace["steps"]}
    assert said["buy"] == said["sell"] == "yes"
    assert trace["first_no"] == "sell"


def test_a_number_to_rank_by_with_no_value_is_the_reason_it_did_not_buy() -> None:
    """A name with nothing to rank it by is never a candidate."""
    day, ticker = _a_buy()
    doc = _buys()
    doc["blocks"].insert(
        1,
        {"id": "roe", "kind": "measure.roe", "v": 1, "set": {}, "in": {"prices": "names"}},
    )
    block(doc, "hold")["in"]["rank"] = "roe"
    trace = _values(doc, day=day, ticker=ticker)["trace"]
    assert trace["decision"] == "not_bought"
    assert trace["sentence"]["en"].startswith("Not bought: the buy rule said yes, but ")
    assert "had no value to rank it by" in trace["sentence"]["en"]
    assert trace["sentence"]["el"] != trace["sentence"]["en"]
    assert trace["first_no"] == "roe"
    assert "roe" in trace["path"]


# ---- the market filter (REQ-STRAT-STUDIO-21) --------------------------------------------


def _filtered() -> dict[str, Any]:
    doc = _buys()
    block(doc, "hold")["set"] |= {
        "market_above_average": True,
        "market_ticker": "MKT.US",
        "market_average": 100,
        "calm_vix_at_most": 27.5,
    }
    return doc


def _with_market(market: GateDays | None, day: str, ticker: str) -> dict[str, Any]:
    return block_values(
        ValuesRequest(_filtered(), NAMES, ticker, day=day, market=market), cache=CACHE
    )


def test_a_buy_the_market_filter_held_back_is_never_called_bought() -> None:
    """A test and the daily run buy nothing new on a day the filter is shut,
    so the values may not either, and they say what held it back."""
    day, ticker = _a_buy()
    last = NAMES[0].timestamps[NAMES[0].count_upto(day) - 1]
    both = GateDays(shut=frozenset({last}), signs=(trend_sign("MKT.US", 100), vix_sign(27.5)))
    answer = _with_market(both, day, ticker)
    trace = answer["trace"]
    assert trace["decision"] == "not_bought"
    assert trace["sentence"]["en"] == (
        "Not bought: the buy rule said yes, but the market filter held back new buys, because "
        "MKT.US was under its 100-day average and the VIX was over 27.5."
    )
    assert "το φίλτρο της αγοράς συγκράτησε τις νέες αγορές, επειδή" in trace["sentence"]["el"]
    assert "27,5" in trace["sentence"]["el"]
    assert trace["first_no"] == "hold"
    hold = next(s for s in trace["steps"] if s["id"] == "hold")
    assert hold["said"] == "no" and "Sells still go through" in hold["text"]["en"]
    holdings = _block(answer, "hold")["holdings"]
    assert holdings["bought"] == holdings["waiting"] == [] and ticker not in holdings["held"]

    # With the filter open every answer is the one without it.
    calm, plain = _with_market(NO_FILTER, day, ticker), _values(BUYS, day=day, ticker=ticker)
    assert calm["trace"] == plain["trace"]
    assert _block(calm, "hold")["holdings"] == _block(plain, "hold")["holdings"]


def test_a_shut_market_filter_lets_sells_through() -> None:
    for i in range(len(NAMES[0]) - 1, 560, -1):
        plain = _block(_values(BUYS, day=_day(i)), "hold")["holdings"]
        if plain["sold"]:
            break
    else:
        raise AssertionError("no sale in the synthetic bars")
    shut = GateDays(shut=frozenset({NAMES[0].timestamps[i]}), signs=(vix_sign(27.5),))
    held_back = _block(_with_market(shut, _day(i), "N00.US"), "hold")["holdings"]
    assert held_back["sold"] == plain["sold"]
    assert held_back["bought"] == []


def test_a_market_filter_that_held_back_every_buy_is_the_step_that_stopped_every_stock() -> None:
    day, ticker = _a_buy()
    always = GateDays(shut=frozenset(NAMES[0].timestamps), signs=(vix_sign(27.5),))
    answer = _with_market(always, day, ticker)
    assert _block(answer, "hold")["holdings"]["held"] == []
    assert answer["stopped_by"]["id"] == "hold"
    assert "the market filter held back every new buy" in answer["stopped_by"]["text"]["en"]
    assert _with_market(NO_FILTER, day, ticker)["stopped_by"] is None


def test_holdings_are_not_guessed_when_the_market_filter_could_not_be_worked_out() -> None:
    day, ticker = _a_buy()
    answer = _with_market(None, day, ticker)
    assert _block(answer, "hold")["reason"] == "error"
    assert answer["trace"] is None
    assert isinstance(_block(answer, "rsi")["value"], float), "the other steps keep their values"


# ---- the next day with a price -----------------------------------------------------------


def test_the_next_day_is_the_next_one_with_a_price() -> None:
    """A step forward crosses a weekend or a holiday: asking for a day with
    no candle answers with the day before it, and would never move on."""
    stamps = [pd.Timestamp(t) for t in NAMES[0].timestamps]
    friday = next(i for i, t in enumerate(stamps) if i > 300 and t.weekday() == 4)
    answer = _values(day=_day(friday))
    assert answer["next_day"] == _day(friday + 1)
    assert (stamps[friday + 1] - stamps[friday]).days == 3
    assert _values()["next_day"] is None, "the last day has no next one"


# ---- candles of an hour ------------------------------------------------------------------


def _hourly(ticker: str, seed: int, days: int = 90) -> NameBars:
    frame = synthetic_bars(days * 7, seed=seed, start="2022-01-03")
    opens = pd.bdate_range("2024-01-02", periods=days)
    frame["timestamp"] = [d + pd.Timedelta(hours=14 + h) for d in opens for h in range(7)]
    return NameBars.of(ticker, frame)


def test_a_trade_of_hourly_candles_is_explained_by_the_candle_before_it() -> None:
    doc = _buys()
    doc["decides"] = {"interval": "1h"}
    names = [_hourly(f"N{i}.US", seed=i + 1) for i in range(5)]
    found = None
    for bars in names:
        for i in range(len(bars) - 2, 300, -1):
            stamp = pd.Timestamp(bars.timestamps[i])
            same_day = pd.Timestamp(bars.timestamps[i + 1]).date() == stamp.date()
            answer = block_values(
                ValuesRequest(doc, names, bars.ticker, day=stamp.isoformat()), cache=CACHE
            )
            if same_day and answer["trace"]["decision"] == "bought":
                found = (bars, i, answer)
                break
        if found:
            break
    assert found, "no buy in the synthetic candles"
    bars, i, answer = found
    alone = [b.upto(int((b.timestamps <= bars.timestamps[i]).sum())) for b in names]
    cut = block_values(ValuesRequest(doc, alone, bars.ticker), cache=SeriesCache())
    assert answer["trace"] == cut["trace"]
    assert answer["day"] == str(bars.timestamps[i])[:10]


def test_hourly_candles_are_never_called_days() -> None:
    doc = _buys()
    doc["decides"] = {"interval": "1h"}
    block(doc, "buy")["set"] = {"all": [["a", "<", 1]]}
    names = [_hourly(f"N{i}.US", seed=i + 1) for i in range(3)]
    stopped = block_values(ValuesRequest(doc, names, "N0.US"), cache=CACHE)["stopped_by"]
    assert stopped["text"]["en"].startswith("In the 500 candles shown")
    assert "κεριά" in stopped["text"]["el"]


# ---- numbers that differ read as different -----------------------------------------------


@pytest.mark.parametrize(
    ("a", "b", "said"),
    [
        (151.23, 151.18, ("151.23", "151.18")),
        (30.04, 30.0, ("30.04", "30.00")),
        (1000.4, 1000.1, ("1,000.4", "1,000.1")),
        (27.4, 30.0, ("27.4", "30")),
        (50.0, 50.0, ("50", "50")),
    ],
)
def test_the_two_sides_of_a_comparison_read_apart(
    a: float, b: float, said: tuple[str, str]
) -> None:
    """ "151.2, over the average at 151.2" reads as a mistake."""
    left, right = apart(a, b)
    assert (left.en, right.en) == said
    assert left.el == left.en.replace(",", "_").replace(".", ",").replace("_", ".")
