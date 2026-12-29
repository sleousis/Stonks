"""Each figure of a chat answer is tied to its ticker, measure, unit, sign and
date (CHAT-GRND-1, CHAT-GRND-2). A number that is somewhere in the tool data
but says something else there is not checked."""

from __future__ import annotations

import random
import time
from datetime import UTC, datetime
from typing import Any

import pytest

from stonks.assistant import tabular
from stonks.assistant.attachments import MAX_TEXT_CHARS
from stonks.assistant.chat_grounding import ToolData, build_grounding
from stonks.assistant.turn.grounding import GROUNDING_SECONDS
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


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        ("Microsoft is more expensive (P/E {}) than Apple ({}).", ("35.1", "28.4")),
        ("Apple's P/E ({1}) is lower than Microsoft's ({0}).", ("35.1", "28.4")),
        ("On P/E, Apple ({1}) trails Microsoft ({0}).", ("35.1", "28.4")),
    ],
)
def test_two_names_with_a_figure_in_brackets_keep_their_own(answer: str, text: tuple[str, str]):
    """ "Apple (28.4) is cheaper than Microsoft (35.1)": the name before the
    second bracket belongs to the second figure."""
    true = say(answer.format(*text), SCREEN)
    assert [f["status"] for f in true] == ["verified", "verified"]
    swapped = say(answer.format(*reversed(text)), SCREEN)
    assert [f.get("mismatch", {}).get("on") for f in swapped] == ["ticker", "ticker"]


def test_a_new_part_of_a_sentence_does_not_borrow_the_last_of_two_names():
    data = tool(
        "compare_fundamentals",
        {
            "rows": [
                {"ticker": "AAPL.US", "revenue": 391.0e9, "net_income": 93.7e9},
                {"ticker": "MSFT.US", "revenue": 245.1e9, "net_income": 88.1e9},
            ]
        },
    )
    figures = say(
        "Revenue was $391 billion at AAPL and $245 billion at MSFT; profits were $93.7 billion"
        " and $88.1 billion.",
        data,
    )
    assert [f["status"] for f in figures] == ["verified"] * 4


def test_what_a_holding_cost_the_person_is_a_loss_in_greek_too():
    data = tool(
        "get_portfolio",
        {"positions": [{"ticker": "KO.US", "avg_cost": 64.2, "unrealized_pnl": -89.18}]},
    )
    for text in ("KO.US cost you $89.18.", "Η KO.US σας έχει κοστίσει 89,18 δολάρια."):
        assert [f["status"] for f in say(text, data)] == ["verified"], text


# ---- numbers the person said first ----------------------------------------------------


@pytest.mark.parametrize(
    ("asked", "answer", "on"),
    [
        ("Is the P/E of AAPL 35.1?", "Yes, AAPL.US has a P/E of 35.1.", "ticker"),
        ("Did I make 5.35% on KO?", "Yes, KO.US has a gain of 5.35%.", "sign"),
    ],
)
def test_agreeing_with_a_wrong_number_of_the_person_is_marked(asked: str, answer: str, on: str):
    [f] = say(answer, SCREEN, BOOK, user_texts=[asked])
    assert f["status"] == "unverified" and f["mismatch"]["on"] == on


def test_an_amount_the_person_chose_is_not_marked():
    """40 shares are also what the book holds of another ticker."""
    book = tool(
        "get_portfolio",
        {"positions": [{"ticker": "KO.US", "quantity": 26}, {"ticker": "NVDA.US", "quantity": 40}]},
    )
    assert say("Buying 40 shares of KO.US it is.", book, user_texts=["buy 40 KO"]) == []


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


@pytest.mark.parametrize(
    ("answer", "file", "text", "on"),
    [
        (
            "Η KO έφερε κέρδος 41,70.",
            "Μετοχή;Τιμή;Κέρδος\nAAPL;231,40;184,20\nKO;64,15;-41,70",
            "41,70",
            "sign",
        ),
        (
            "The dividends were 12.50 EUR.",
            "Statement of account\nDividends received 84.12 EUR\nFees paid 12.50 EUR",
            "12.50",
            "measure",
        ),
        (
            "AAPL.US has a P/E of 35.1.",
            "Watch list\nAAPL.US: P/E 28.4\nMSFT.US: P/E 35.1",
            "35.1",
            "ticker",
        ),
    ],
)
def test_a_mix_up_of_a_file_is_caught(answer: str, file: str, text: str, on: str):
    [f] = say(answer, files=[("mine.txt", file)])
    assert (f["text"], f["status"], f["mismatch"]["on"]) == (text, "unverified", on)


@pytest.mark.parametrize(
    "answer",
    [
        "The AAPL sale at 231.40 made 184.20.",
        "The AAPL sale at 231.40 made you about 184.20.",
        "The KO sale at 64.15 lost 41.70.",
        "Η πώληση της AAPL στα 231,40 κέρδισε 184,20.",
    ],
)
def test_a_verb_belongs_to_the_figure_right_after_it(answer: str):
    """ "231.40 made 184.20": the price made nothing."""
    figures = say(answer, files=[("trades.csv", TRADES_CSV)])
    assert [f["status"] for f in figures] == ["verified", "verified"]
    assert [f["source"]["measure"]["id"] for f in figures] == ["price", "realised_pnl"]


def test_the_size_of_an_attached_table_is_a_figure_of_the_file():
    """The summary the model reads says how many rows the file has."""
    rows = [f"T{i:03d},{10 + i * 1.37:.2f},{i * 2.5:.2f}" for i in range(1, 300)]
    table = tabular.summarize(
        "\n".join(["Ticker,Price,Profit", *rows]).encode(),
        delimiter=None,
        max_rows=40,
        max_columns=20,
    )
    answer = "The file has 299 rows and I can read the first 40. T002 made a profit of 5.00."
    size, shown, profit = say(answer, files=[("trades.csv", table.as_text())])
    assert size["status"] == shown["status"] == profit["status"] == "verified"
    assert "ticker" not in size["source"] and "ticker" not in shown["source"]
    assert profit["source"]["ticker"] == "T002"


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


def test_the_largest_file_is_checked_well_inside_the_time_limit():
    """A check that runs out of time marks every figure as not checked. Here
    nothing in the file is a cost, a fee or a P/E, so nothing ends a search."""
    rnd = random.Random(1)
    lines = ["Date,Price,Quantity,Weight,Volume"]
    size = len(lines[0])
    while size < MAX_TEXT_CHARS - 40:
        day = f"2026-{rnd.randrange(1, 13):02d}-{rnd.randrange(1, 29):02d}"
        lines.append(
            f"{day},{rnd.uniform(1, 400):.2f},{rnd.randrange(400)},{rnd.uniform(1, 99):.1f}"
        )
        lines[-1] += f",{rnd.randrange(400)}"
        size += len(lines[-1]) + 1
    answer = "\n".join(
        f"The costs were {rnd.uniform(11, 390):.0f}, the fees {rnd.uniform(11, 300):.0f}"
        f" and the P/E {rnd.uniform(11, 300):.0f}."
        for _ in range(40)
    )
    started = time.process_time()
    assert len(say(answer, files=[("t.csv", "\n".join(lines))])) == 120
    assert time.process_time() - started < GROUNDING_SECONDS / 2


@pytest.mark.parametrize("answer", ["1" * 20_000, "*" * 20_000 + "28.4" + "*" * 20_000])
def test_a_long_run_of_one_sign_does_not_stall_the_check(answer: str):
    started = time.process_time()
    say(answer, SCREEN)
    assert time.process_time() - started < 1.5


# ---- figures a tool says in words ---------------------------------------------------------

_PE_ROWS = [
    {"ticker": "AAPL.US", "name": "Apple Inc", "pe": 28.4},
    {"ticker": "MSFT.US", "name": "Microsoft Corporation", "pe": 35.1},
]
#: Tools that say their figures again in a sentence, a title or a note.
SAID_AGAIN = tool(
    "get_briefing",
    {
        "rows": _PE_ROWS,
        "summary": "AAPL.US trades at a P/E of 28.4 and MSFT.US at 35.1.",
        "lines": [
            {"key": "a", "text": "Apple has a P/E of 28.4."},
            {"key": "b", "text": "Your portfolio lost 86.31 USD on Monday."},
        ],
        "notes": [
            {"ticker": "AAPL.US", "note": "the dividend yield is 0.45%"},
            {"ticker": "MSFT.US", "note": "the dividend yield is 0.72%"},
        ],
    },
    "brief1",
)


@pytest.mark.parametrize(
    ("answer", "text", "on"),
    [
        ("AAPL.US has a P/E of 35.1.", "35.1", "ticker"),
        ("AAPL.US trades at 28.4 dollars.", "28.4", "unit"),
        ("Your portfolio gained 86.31 USD on Monday.", "86.31", "sign"),
        ("AAPL.US trades at a P/E of 86.31.", "86.31", "measure"),
        ("MSFT.US has a dividend yield of 0.45%.", "0.45%", "ticker"),
        ("Η MSFT.US έχει P/E 28,4.", "28,4", "ticker"),
    ],
)
def test_words_of_a_tool_do_not_let_a_mix_up_pass(answer: str, text: str, on: str):
    """A sentence in a result is read like the answer is: a number in it is
    not free to be anything."""
    [f] = say(answer, SAID_AGAIN)
    assert (f["text"], f["status"], f["mismatch"]["on"]) == (text, "unverified", on)


@pytest.mark.parametrize(
    "answer",
    [
        "AAPL.US has a P/E of 28.4 and MSFT.US 35.1.",
        "Your portfolio lost 86.31 USD on Monday.",
        "You were down 86.31 on Monday.",
        "Microsoft yields 0.72%, Apple 0.45%.",
    ],
)
def test_true_figures_of_a_tool_s_words_are_checked(answer: str):
    figures = say(answer, SAID_AGAIN)
    assert figures and {f["status"] for f in figures} == {"verified"}


def test_a_figure_of_a_tool_s_words_names_what_the_words_say():
    data = tool("get_news", {"items": [{"title": "AAPL.US jumps 3.4% after its event"}]}, "n1")
    [f] = say("AAPL.US rose 3.4%.", data)
    assert f["status"] == "verified"
    assert f["source"]["ticker"] == "AAPL.US" and f["source"]["measure"]["id"] == "gain"
    [g] = say("AAPL.US fell 3.4%.", data)
    assert g["mismatch"] == {"on": "sign", "said": "loss"} and g["source"]["value"] == 0.034


def test_words_that_say_nothing_of_a_number_hold_nothing_against_it():
    data = tool(
        "get_news", {"items": [{"ticker": "KO.US", "title": "Nvidia, Apple: 3.4% and 2.9%"}]}
    )
    figures = say("Nvidia rose 3.4% while AAPL.US fell 2.9%.", data)
    assert [f["status"] for f in figures] == ["verified", "verified"]
