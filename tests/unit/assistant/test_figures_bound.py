"""Each figure of a chat answer is tied to its ticker, measure, unit, sign and
date (CHAT-GRND-1, CHAT-GRND-2). A number that is somewhere in the tool data
but says something else there is not checked."""

from __future__ import annotations

import random
from datetime import UTC, datetime
from typing import Any

import pytest

from stonks.assistant.chat_grounding import ToolData, build_grounding
from tests.unit.assistant.figure_answers import (
    BACKTEST,
    BOOK,
    SCREEN,
    TRADES_CSV,
    TRUE_ANSWERS,
    WEEK,
    WRONG_ANSWERS,
    FigureAnswer,
    bars,
    filled,
    tool,
)

NOW = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)


def ground(case: FigureAnswer) -> dict[str, Any]:
    return build_grounding(
        case.answer, list(case.tools), message_id=7, now=NOW, files=list(case.files)
    )


def say(answer: str, *tools: ToolData, **kw: Any) -> list[dict[str, Any]]:
    return build_grounding(answer, list(tools), message_id=7, now=NOW, **kw)["figures"]


def _ids(case: FigureAnswer) -> str:
    return case.name


@pytest.mark.parametrize("case", [filled(c) for c in TRUE_ANSWERS], ids=_ids)
def test_a_true_answer_is_checked_in_full(case: FigureAnswer):
    figures = ground(case)["figures"]
    assert figures, "the answer has figures to check"
    bad = {f["text"]: f.get("mismatch", f["status"]) for f in figures if f["status"] != "verified"}
    assert bad == {}


@pytest.mark.parametrize("case", WRONG_ANSWERS, ids=_ids)
def test_a_planted_error_is_not_checked(case: FigureAnswer):
    figures = ground(case)["figures"]
    found = {
        f["text"]: f["mismatch"]["on"]
        for f in figures
        if f["status"] == "unverified" and "mismatch" in f
    }
    assert found == dict(case.wrong)
    # and the check flags nothing else in the answer
    assert [f["text"] for f in figures if f["status"] != "verified"] == list(found)


# ---- what a checked figure names ------------------------------------------------------


def test_a_checked_figure_names_its_ticker_measure_day_and_value():
    [f] = say("AAPL.US closed at 249.15 on 9 December 2026.", WEEK)
    src = f["source"]
    assert src["ticker"] == "AAPL.US"
    assert src["measure"] == {"id": "close", "label": "Close"}
    assert src["field"] == "close" and src["day"] == "2026-12-09"
    assert src["value"] == 249.15 and src["currency"] == "USD"
    assert src["toolCallId"] == "bars1" and src["key"] == "AAPL.US"


def test_a_mismatch_names_what_the_answer_said_and_what_the_data_holds():
    [f] = say("AAPL has a P/E of 35.1.", SCREEN)
    assert f["status"] == "unverified"
    assert f["mismatch"] == {"on": "ticker", "said": "AAPL.US"}
    assert f["source"]["ticker"] == "MSFT.US" and f["source"]["measure"]["id"] == "pe"
    [g] = say("The price of MSFT.US is 35.1.", SCREEN)
    assert g["mismatch"] == {"on": "measure", "said": "price"}
    [h] = say("KO.US has a gain of 5.35%.", BOOK)
    assert h["mismatch"] == {"on": "sign", "said": "gain"} and h["source"]["value"] == -0.0535
    [d] = say("AAPL.US closed at 249.15 on 14 December.", WEEK)
    assert d["mismatch"] == {"on": "date", "said": "2026-12-14"}
    assert d["source"]["day"] == "2026-12-09"


def test_a_number_nothing_holds_is_unverified_with_no_mismatch():
    [f] = say("AAPL has a beta of 1.87.", SCREEN)
    assert f == {"text": "1.87", "occurrence": 0, "status": "unverified"}


# ---- whole dollars and long lists -----------------------------------------------------


def test_invented_whole_dollar_prices_no_longer_pass_against_a_long_series():
    """With 60 bars almost every whole dollar inside the range is close to
    some bar. A rounded price needs its day, or it must be the newest, the
    oldest, the highest or the lowest."""
    series = bars()
    closes = [b["close"] for b in series.result["result"]["bars"]]
    prices = range(int(min(closes)) + 2, int(max(closes)) - 1)
    true = {f"{closes[-1]:.0f}", f"{closes[0]:.0f}"}
    passed = [
        p
        for p in prices
        if str(p) not in true and say(f"AAPL.US trades at ${p}.", series)[0]["status"] == "verified"
    ]
    assert len(passed) <= 0.05 * len(prices), passed


def test_a_rounded_price_of_a_named_day_is_checked():
    [f] = say("On 9 December AAPL.US closed near $249.", bars(n=5), WEEK)
    assert f["status"] == "verified" and f["source"]["day"] == "2026-12-09"


def test_a_rounded_figure_of_a_long_list_needs_its_ticker():
    rnd = random.Random(3)
    rows = [
        {
            "ticker": f"AB{chr(65 + i // 26)}{chr(65 + i % 26)}.US",
            "pe": round(rnd.uniform(9, 45), 1),
        }
        for i in range(50)
    ]
    data = tool("run_screen", {"rows": rows})
    [f] = say("A typical P/E in this list is 27.", data)
    assert f["status"] == "unverified"
    row = rows[7]
    [g] = say(f"{row['ticker']} has a P/E of {row['pe']:.0f}.", data)
    assert g["status"] == "verified" and g["source"]["ticker"] == row["ticker"]


# ---- the check stays lenient where the answer is not clear ----------------------------


def test_an_unknown_name_never_borrows_the_ticker_before_it():
    data = tool(
        "compare_tickers",
        {
            "series": [
                {"ticker": "AAPL.US", "total_return": 0.05},
                {"ticker": "GSPC.INDX", "total_return": 0.012},
            ]
        },
    )
    figures = say("AAPL.US gained 5%, while the index gained 1.2%.", data)
    assert [f["status"] for f in figures] == ["verified", "verified"]


def test_two_tickers_before_a_figure_accept_either():
    figures = say("MSFT is pricier than AAPL at 35.1 times earnings.", SCREEN)
    assert [f["status"] for f in figures] == ["verified"]


def test_levels_after_a_fall_are_not_read_as_losses():
    figures = say("AAPL.US fell to 247.02 on 10 December, down from 249.15.", WEEK)
    assert [f["status"] for f in figures] == ["verified", "verified"]


def test_a_drawdown_may_be_written_with_or_without_its_minus():
    for text in ("Max drawdown 18.7%.", "Max drawdown -18.7%.", "It fell 18.7% at the worst."):
        assert [f["status"] for f in say(text, BACKTEST)] == ["verified"], text


def test_names_and_time_spans_are_not_figures():
    answer = (
        "Against the S&P 500 and the Nasdaq 100, over the last 30 days, the 50-day average and"
        " the 52-week high still point up. Dec 14 was quiet, and so was 11 Dec."
    )
    assert say(answer, WEEK) == []


def test_a_span_that_a_tool_returned_is_still_checked():
    data = tool("get_market_breadth", {"high_low_window": 252})
    [f] = say("Highs are counted over the last 252 days.", data)
    assert f["status"] == "verified"


# ---- forms of a number ----------------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        "Apple's market cap is $3.85 trillion.",
        "Apple's market cap is 3.85T USD.",
        "Η κεφαλαιοποίηση της Apple είναι 3,85 τρισεκατομμύρια δολάρια.",
        "Apple's market cap is 3,850 billion USD.",
        "Apple's dividend yield is 0.45 percent.",
        "Η μερισματική απόδοση της Apple είναι 0,45 τοις εκατό.",
        "Apple trades at 28.4x earnings.",
    ],
)
def test_units_written_as_words_are_read(answer: str):
    [f] = say(answer, SCREEN)
    assert f["status"] == "verified"


def test_a_multiple_is_read_whole():
    """``28.9x`` was read as 28 before, and then matched 28.4."""
    [f] = say("Apple trades at 28.9x earnings.", SCREEN)
    assert f["text"].startswith("28.9") and f["status"] == "unverified"


# ---- files -----------------------------------------------------------------------------


def test_a_figure_of_an_attached_file_names_the_file():
    [f] = say("The AAPL sale made 184.20.", files=[("trades.csv", TRADES_CSV)])
    assert f["status"] == "verified"
    src = f["source"]
    assert src["file"] == "trades.csv" and src["toolCallId"] is None
    assert src["ticker"] == "AAPL" and src["measure"]["id"] == "realised_pnl"


def test_a_file_never_dates_the_answer():
    """An old file says nothing about how old Stonks' own prices are."""
    g = build_grounding(
        "The AAPL sale made 184.20.",
        [],
        message_id=1,
        now=NOW,
        files=[("trades.csv", TRADES_CSV)],
    )
    assert g["asOf"] is None and g["stale"] is None and g["brokerSync"] is None


def test_a_tool_figure_wins_over_the_same_number_in_a_file():
    [f] = say("AAPL.US has a P/E of 28.4.", SCREEN, files=[("n.txt", "P/E of AAPL 28.4")])
    assert f["source"]["toolCallId"] == "scr1"
