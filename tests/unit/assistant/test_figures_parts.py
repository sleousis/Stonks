"""The parts of the figure check on their own: measures, days, facts, files and
the numbers that are no figures (CHAT-GRND-1)."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from stonks.assistant.figures import measures, phrases
from stonks.assistant.figures.dates import read_days, read_months, read_weekdays, read_years
from stonks.assistant.figures.facts import Fact, ToolData, tickers_in, walk_tools
from stonks.assistant.figures.files import as_tools, read_parts
from stonks.assistant.figures.free import index_names, time_spans
from stonks.assistant.figures.page import Names
from stonks.assistant.figures.words import fold
from stonks.assistant.grounding import extract_numbers


def _facts(result: object, **arguments: object) -> list[Fact]:
    return walk_tools([ToolData("c1", "get_x", arguments, {"ok": True, "result": result})]).facts


# ---- measures --------------------------------------------------------------------------


def test_every_measure_has_a_parent_that_exists_and_words_or_keys():
    for m in measures.MEASURES:
        assert m.parent is None or m.parent in measures.BY_ID, m.id
        assert all(a in measures.BY_ID for a in m.also), m.id
        assert m.words or m.keys or m.id == "rows", m.id


@pytest.mark.parametrize(
    ("key", "measure", "unit"),
    [
        ("pe_ratio", "pe", "ratio"),
        ("forward_pe", "pe_forward", "ratio"),
        ("adj_close", "close", "money"),
        ("unrealized_pnl_pct", "unrealised_pnl", "percent"),
        ("maxDrawdown", "drawdown", "percent"),
        ("return_12m", "return", "percent"),
        ("cost_per_share", "avg_cost", "money"),
        ("dollar_volume_20d", "dollar_volume", "money"),
        ("Dividend yield", "dividend_yield", "percent"),
        ("trade_count", "trade_count", "count"),
        ("win_rate", "win_rate", "percent"),
    ],
)
def test_a_result_key_says_its_measure_and_unit(key: str, measure: str, unit: str):
    held = measures.of_key(key)
    assert held == {measure}
    assert measures.unit_of(key, held, whole=False) == unit


def test_a_key_nobody_knows_says_nothing():
    assert measures.of_key("foo_bar") == frozenset()
    assert measures.unit_of("rate", (), whole=False) == "any"
    assert measures.agree({"pe"}, ()) and measures.agree((), {"pe"})


@pytest.mark.parametrize(
    ("said", "held", "fits"),
    [
        ("price", "close", True),
        ("close", "price", True),
        ("pe", "price", False),
        ("return", "cagr", True),
        ("cagr", "total_return", False),
        ("sharpe", "sortino", False),
        ("gain", "unrealised_pnl", True),
        ("limit_price", "close", False),
        ("limit_price", "fill_price", False),
        ("entry_price", "fill_price", True),
        ("win", "loss", False),
    ],
)
def test_words_fit_a_measure_on_the_same_line_of_the_tree(said: str, held: str, fits: bool):
    assert measures.fits(said, held) is fits


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        ("a price to earnings of", ["pe"]),
        ("the return on equity is", ["roe"]),
        ("net profit margin", ["net_margin"]),
        ("η μερισματική απόδοση", ["dividend_yield"]),
        ("μέγιστη πτώση και δείκτη Sharpe", ["drawdown", "sharpe"]),
        ("it trades at 251", ["price"]),
        ("it made 214 trades", ["trade_count"]),
        ("a high P/E", ["pe"]),
        ("the high on Friday", ["high"]),
    ],
)
def test_the_longest_words_win(text: str, ids: list[str]):
    assert [mid for _, _, mid in measures.in_words(fold(text))] == ids


# ---- days ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("on 2026-12-14T00:00:00Z", ["2026-12-14"]),
        ("on 14 December 2026.", ["2026-12-14"]),
        ("on December 14, 2026,", ["2026-12-14"]),
        ("Dec 14 and 11 Dec.", ["2026-12-14", "2026-12-11"]),
        ("in March 2025", ["2025-03"]),
        ("στις 14 Δεκεμβρίου 2026.", ["2026-12-14"]),
        ("από 8 Δεκ. έως 3 Μαΐου", ["2026-12-08", "2026-05-03"]),
        ("between 8 and 14 December", ["2026-12-08", "2026-12-14"]),
        ("Dec 8-14 was calm", ["2026-12-08", "2026-12-14"]),
        ("it may 10 times rise, 31 February, 10 decades", []),
    ],
)
def test_written_days_are_read_in_english_and_greek(text: str, days: list[str]):
    assert [d.iso(year=2026) for d in read_days(text)] == days


def test_a_full_stop_after_a_month_ends_the_sentence_only_after_its_full_name():
    text = "On 14 December. Then 11 Dec. was calm."
    assert [text[d.start : d.end] for d in read_days(text)] == ["14 December", "11 Dec."]


def test_weekdays_and_years_name_the_days_they_may_mean():
    [friday] = read_weekdays("on Friday")
    assert friday.holds(date(2026, 12, 11)) and not friday.holds(date(2026, 12, 14))
    [year] = read_years("in fiscal 2025")
    # accounts that end in January 2026 are often called 2025
    assert year.holds(date(2025, 9, 30)) and year.holds(date(2026, 1, 31))
    assert not year.holds(date(2024, 9, 30))
    assert read_years("a price of 2025 USD") == []


def test_a_month_alone_is_a_time_and_the_word_may_is_none():
    text = "It was 3.63% in November, from 3.88% in October. Τον Μάρτιο έπεσε."
    assert [d.month for d in read_months(text)] == [11, 10, 3]
    assert read_months("It may rise. We march on. | may |") == []
    assert [d.month for d in read_months("| May | 3.88% |")] == [5]


# ---- facts -----------------------------------------------------------------------------


def test_a_row_gives_its_figures_ticker_day_sign_and_currency():
    rows = [{"ticker": "KO.US", "date": "2026-12-14", "currency": "USD", "day_change": -1.2}]
    fact = next(f for f in _facts(rows) if f.field == "day_change")
    assert (fact.value, fact.size, fact.ticker) == (-1.2, 1.2, "KO.US")
    assert (fact.day, fact.currency, fact.measures) == (date(2026, 12, 14), "USD", {"gain"})


def test_a_value_is_named_by_the_metric_beside_it():
    [fact] = [f for f in _facts({"metric": "sharpe", "value": 0.94}) if f.size == 0.94]
    assert fact.measures == {"sharpe"}
    [bare] = [f for f in _facts({"label": "This month", "value": 0.0184}) if f.size == 0.0184]
    assert bare.measures == frozenset() and bare.unit == "any"


def test_an_object_keyed_by_ticker_gives_each_value_its_ticker():
    facts = {f.ticker: f for f in _facts({"positions": {"AAPL.US": 10, "KO.US": 45}})}
    assert facts["AAPL.US"].value == 10 and facts["KO.US"].value == 45


def test_named_rows_of_one_list_are_told_apart():
    result = {"items": [{"name": "Main", "cash": 1.5}, {"name": "Savings", "cash": 2.5}]}
    walk = walk_tools([ToolData("c1", "list_portfolios", {}, result)])
    held = {f.value: f.entities for f in walk.facts if f.field == "cash"}
    assert held[1.5] != held[2.5]
    assert walk.names["Main"] == set(held[1.5])


@pytest.mark.parametrize(
    ("result", "row"),
    [
        ({"id": "pf_1", "name": "Marks book", "cash": 1.5}, "Marks book"),
        ({"sectors": [{"key": "Technology", "weight": 1.5}]}, "Technology"),
        ({"rows": [{"strike": 250.0, "type": "call", "iv": 1.5}]}, "250 call"),
        ({"rows": [{"strike": 250.0, "put": {"iv": 1.5}}]}, "250 put"),
        ({"name": "Main", "positions": [{"ticker": "KO.US", "price": 1.5}]}, "Main"),
        ({"ticker": "KO.US", "name": "Coca-Cola", "price": 1.5}, None),
    ],
)
def test_the_row_of_a_figure_has_the_name_people_read(result: object, row: str | None):
    assert [f.row for f in _facts(result) if f.size == 1.5] == [row]


def test_an_option_is_known_by_its_strike_and_side():
    chain = {
        "underlying": "AAPL.US",
        "rows": [{"strike": 250, "call": {"iv": 0.27}, "put": {"iv": 0.3}}],
    }
    names = Names(walk_tools([ToolData("c1", "get_x", {}, chain)]).names)
    [call] = names.find("the 250 call has an IV of 27%")
    [both] = names.find("and the 250 strike")
    assert len(call.entities) == 1 and len(both.entities) == 2
    assert names.numbered("the 250 call") == [(0, 12)]  # the strike is no figure then


def test_a_lower_case_word_is_a_name_only_beside_what_it_names():
    rows = {"items": [{"id": "momentum_ab12", "name": "Momentum"}, {"id": "v", "name": "Value"}]}
    names = Names(walk_tools([ToolData("c1", "get_x", {}, rows)]).names)
    assert len(names.find("the momentum strategy fell")) == 1
    assert names.find("the momentum of the stock") == []


def test_a_company_name_loses_its_legal_ending():
    walk = walk_tools([ToolData("c1", "x", {}, [{"ticker": "KO.US", "name": "Coca-Cola Company"}])])
    assert set(walk.names) == {"KO.US", "KO", "Coca-Cola Company", "Coca-Cola"}


def test_a_name_in_capitals_is_known_as_a_sentence_writes_it():
    rows = [
        {"ticker": "NVDA.US", "name": "NVIDIA Corporation"},
        {"ticker": "IBM.US", "name": "IBM Corp"},
    ]
    known = walk_tools([ToolData("c1", "x", {}, rows)]).names
    assert "Nvidia" in known and "Ibm" not in known


def test_the_tickers_of_the_results_are_found_wherever_they_stand():
    data = ToolData(
        "c1", "get_x", {"tickers": ["KO.US"]}, {"rows": [{"ticker": "MSFT.US"}], "AAPL.US": 1}
    )
    assert tickers_in([data]) == ["AAPL.US", "KO.US", "MSFT.US"]
    assert tickers_in([ToolData("c1", "get_x", {}, {"note": "Sell AAPL.US now"})]) == []


def test_the_length_of_a_cut_list_is_no_fact():
    cut = [{"a": 1.5}, {"truncated": True, "total": 40, "shown": 1}]
    counts = [f.value for f in _facts(cut) if f.unit == "count"]
    assert counts == [40.0]


def test_values_that_are_no_figures_are_skipped():
    """A NaN in the list would break the search by value, and is no JSON."""
    odd = {"pe": float("nan"), "beta": float("inf"), "cash": 10**400, "note": "9" * 500}
    assert [f.value for f in _facts({**odd, "sharpe": 0.94})] == [0.94]


# ---- files -----------------------------------------------------------------------------


def test_the_parts_of_the_prompt_give_the_files_back():
    part = '<attachment trust="untrusted" name="a.csv">\nTicker,Price\nKO,64.15\n</attachment>'
    assert read_parts([part, "plain words"]) == [("a.csv", "Ticker,Price\nKO,64.15")]


@pytest.mark.parametrize(
    "text",
    [
        "Ticker,Date,Realised P&L\nKO,2026-11-05,-41.70\nAAPL,2026-11-03,184.20",
        "Ticker;Date;Realised P&L\nKO;2026-11-05;-41,70\nAAPL;2026-11-03;184,20",
        "Ticker\tDate\tRealised P&L\nKO\t5 Nov 2026\t(41.70)\nAAPL\t3 Nov 2026\t184.20",
        "| Ticker | Date | Realised P&L |\n|---|---|---|\n| KO | 2026-11-05 | -41.70 |\n",
        "CSV table: 2 data rows, 3 columns.\nTicker,Date,Realised P&L\nKO,2026-11-05,-41.70",
    ],
)
def test_a_table_in_a_file_is_read_by_its_header(text: str):
    facts = walk_tools(as_tools([("t.csv", text)])).facts
    [ko] = [f for f in facts if f.size == 41.7]
    assert (ko.value, ko.ticker, ko.day) == (-41.7, "KO", date(2026, 11, 5))
    assert ko.measures == {"realised_pnl"} and ko.from_file


def test_words_in_a_file_are_facts_of_no_measure():
    facts = walk_tools(
        as_tools([("rules.md", "# Rules\nStop at 8%, never more, says 1 note.")])
    ).facts
    assert all(f.worded for f in facts if f.unit != "count")
    assert 8.0 in {f.value for f in facts}


# ---- numbers and names ------------------------------------------------------------------


def test_index_names_and_spans_of_time_are_no_figures():
    text = "The S&P 500 and FTSE 100 over the last 30 days, a 50-day average, RSI(14), top 10."
    names = [text[a:b] for a, b in index_names(text)]
    assert names == ["S&P 500", "FTSE 100"]
    spans = {m.text for m in extract_numbers(text) if m.start in time_spans(text)}
    assert spans == {"30", "50", "14", "10"}


@pytest.mark.parametrize(
    "text", ["On 95% of days you lose less.", "VaR 95%", "με εμπιστοσύνη: 99% των ημερών"]
)
def test_the_level_of_a_risk_figure_is_no_figure(text: str):
    assert [m.start in time_spans(text) for m in extract_numbers(text)] == [True]


def test_a_length_of_time_on_its_own_stays_a_figure():
    text = "You held it for 47 days."
    assert [m.start in time_spans(text) for m in extract_numbers(text)] == [False]


@pytest.mark.parametrize(
    ("before", "direction"),
    [
        ("it lost ", -1),
        ("it fell to ", 0),
        ("up ", 1),
        ("down from ", 0),
        ("missed by ", -1),
        ("below ", 0),
        ("a profit or loss of ", 0),
        ("η μετοχή έχασε ", -1),
        ("με κέρδος ", 1),
        ("you may lose more than ", -1),
        ("it rose to more than ", 0),
        ("μπορεί να χάσετε περισσότερο από ", -1),
    ],
)
def test_the_words_before_a_figure_give_its_direction(before: str, direction: int):
    assert phrases.direction_before(fold(before)) == direction


def test_folding_keeps_the_length_of_the_text():
    text = "Η μέγιστη ΠΤΏΣΗ ήταν İ 18,7%, Straße ς"
    assert len(fold(text)) == len(text)


def test_the_console_names_every_measure_the_server_can_send():
    """The console translates a measure by its id, so both lists must agree."""
    source = Path("web/src/app/pages/assistant/chat/grounding/figure-source.ts")
    text = source.read_text(encoding="utf-8")
    shown = dict(re.findall(r"^  (\w+): msg\('([^']+)'\),$", text, re.M))
    assert shown == {m.id: m.label for m in measures.MEASURES}
