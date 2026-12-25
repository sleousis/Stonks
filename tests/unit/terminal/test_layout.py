"""Lines for the terminal: width in cells, wrapping, Markdown as it arrives
(REQ-API-CLI-19)."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stonks.terminal.layout import Line, cells, cut_line, pad, plain, wrap
from stonks.terminal.markdown import Markdown, render

REPORT = """## Your paper book

It is worth **12,400.50 EUR**, up `1.2%` since *Friday*. See [the portfolio](/insights).

- Cash is 1,000 EUR, which is less than the limit you set for this portfolio last week.
- `AAPL.US` is the largest position
  1. a nested point

| Ticker | Quantity | Value |
|:---|---:|---:|
| AAPL.US | 10 | 1,912.00 |
| ASML.AS | 2 | 1,300.50 |

```python
a = 5 * 3  # **not bold**
```
> Backtest, not a promise.

The max_order_notional rule passed: 5 * 3 = 15.
"""

GREEK = (
    "Το χαρτοφυλάκιο αξίζει **12.400,50 €** και η μεγαλύτερη θέση είναι η `AAPL.US`,"
    " με άνοδο 1,2% από την Παρασκευή."
)


def texts(lines: list[Line]) -> list[str]:
    return [plain(line) for line in lines]


def streamed(text: str, size: int, width: int) -> list[Line]:
    md = Markdown(lambda: width)
    out: list[Line] = []
    for i in range(0, len(text), size):
        out += md.feed(text[i : i + size])
    return out + md.finish()


def test_cells_count_what_the_terminal_draws() -> None:
    assert cells("Αξία") == 4
    assert cells("日本") == 4
    assert cells("e\u0301") == 1
    assert pad("日本", 6) == "日本  "
    assert pad("12", 5, right=True) == "   12"


def test_a_line_is_cut_and_keeps_its_styles() -> None:
    line: Line = [("dim", "Κύριο "), ("live", "LIVE"), ("dim", " | How is it?")]
    assert cut_line(line, 40) == line
    assert cut_line(line, 14) == [("dim", "Κύριο "), ("live", "LIVE"), ("dim", " |…")]
    assert cut_line(line, 9) == [("dim", "Κύριο "), ("live", "LI…")]


def test_wrap_keeps_styles_and_a_hanging_indent() -> None:
    line: Line = [("", "one two "), ("strong", "three four"), ("", " five")]
    rows = wrap(line, 14, indent="  ")
    assert texts(rows) == ["one two three", "  four five"]
    assert rows[0][-1] == ("strong", "three")
    assert rows[1][1] == ("strong", "four")


def test_wrap_breaks_a_word_longer_than_the_line() -> None:
    assert texts(wrap([("", "x" * 25)], 10)) == ["x" * 10, "x" * 10, "x" * 5]
    rows = texts(wrap([("", "a " + "x" * 20 + " b")], 10, indent="  "))
    assert rows == ["a", "  " + "x" * 8, "  " + "x" * 8, "  xxxx b"]
    assert len(wrap([("", "日本" * 9)], 8, indent=" " * 12)) < 40


@pytest.mark.parametrize("width", [30, 40, 80, 160])
@pytest.mark.parametrize("text", [REPORT, GREEK], ids=["report", "greek"])
def test_a_stream_reads_the_same_in_any_pieces(text: str, width: int) -> None:
    whole = render(text, width)
    for size in (1, 3, 7, 50):
        assert streamed(text, size, width) == whole


#: What a model writes, also by mistake: every mark, whole, half or empty.
PIECES = ("**", "*", "`", "```", "[", "](", ")", "[](x)", "![](a.png)", "[a](/b)", "\\", "_")
PIECES += ("|", "| a | b |", "|---|---|", "# ", "- ", "1. ", "> ", "---", "\n", " ", "\t", "word")
PIECES += ("Αξία", "日本", "12.5%", "x" * 30)


@settings(max_examples=300, deadline=None)
@given(
    text=st.lists(st.sampled_from(PIECES), max_size=14).map("".join),
    size=st.integers(1, 5),
    width=st.sampled_from([20, 40, 80]),
)
def test_no_text_breaks_the_page(text: str, size: int, width: int) -> None:
    whole = render(text, width)
    assert texts(streamed(text, size, width)) == texts(whole)
    assert all(cells(plain(line)) <= width for line in whole)


@pytest.mark.parametrize("width", [30, 40, 80, 160])
def test_no_line_is_wider_than_the_terminal(width: int) -> None:
    for text in (REPORT, GREEK, "日本語" * 40, "| a | b |\n|---|---|\n| " + "x" * 200 + " | 2 |"):
        for line in render(text, width):
            assert cells(plain(line)) <= width


def test_markdown_marks_become_styles() -> None:
    lines = render(REPORT, 80)
    assert lines[0] == [("strong", "Your paper book")]
    first = lines[2]
    assert ("strong", "12,400.50 EUR") in first
    assert ("code", "1.2%") in first
    assert "Friday" in plain(first) and "*" not in plain(first)


def test_a_link_shows_its_address() -> None:
    [line] = render("See [the bank](https://evil.test/x).", 80)
    assert plain(line) == "See the bank (https://evil.test/x)."
    [same] = render("[https://a.test](https://a.test)", 80)
    assert plain(same) == "https://a.test"


def test_a_link_without_words_is_its_address() -> None:
    assert texts(render("See [](https://a.test) and []().", 80)) == ["See https://a.test and ."]


def test_a_page_of_the_console_gets_its_full_address() -> None:
    [line] = render("[Orders](/orders)", 80, base="http://127.0.0.1:8000")
    assert plain(line) == "Orders (http://127.0.0.1:8000/orders)"


def test_a_list_hangs_under_its_text() -> None:
    rows = texts(render(REPORT, 40))
    start = next(i for i, r in enumerate(rows) if r.startswith("- Cash"))
    assert rows[start + 1].startswith("  ") and not rows[start + 1].startswith("   ")


def test_a_table_is_aligned_and_its_numbers_sit_right() -> None:
    rows = texts(render(REPORT, 80))
    at = rows.index("Ticker   Quantity     Value")
    assert rows[at + 2] == "AAPL.US        10  1,912.00"
    assert rows[at + 3] == "ASML.AS         2  1,300.50"


def test_a_table_too_wide_is_stacked() -> None:
    table = (
        "| Ticker | Company name | Value |\n|---|---|---|\n| AAPL.US | Apple Incorporated | 12 |"
    )
    rows = texts(render(table, 24))
    assert rows == ["Ticker: AAPL.US", "Company name: Apple", "  Incorporated", "Value: 12"]


def test_code_keeps_its_marks() -> None:
    assert "  a = 5 * 3  # **not bold**" in texts(render(REPORT, 80))


def test_stars_and_underscores_that_mean_themselves_stay() -> None:
    rows = texts(render(REPORT, 80))
    assert rows[-1] == "The max_order_notional rule passed: 5 * 3 = 15."


def test_an_unclosed_mark_keeps_its_text() -> None:
    assert texts(render("a **bold", 80)) == ["a bold"]
    assert texts(render("a [link", 80)) == ["a [link"]
    assert texts(render("a `code", 80)) == ["a code"]


def test_the_unfinished_line_can_be_shown_while_it_grows() -> None:
    md = Markdown(lambda: 40)
    assert md.feed("Your **paper") == []
    assert plain(md.tail()) == "Your paper"
    done = md.feed(" book** is worth 12,400 EUR today, more than")
    assert texts(done) == ["Your paper book is worth 12,400 EUR"]
    assert plain(md.tail()) == "today, more than"
    assert texts(md.finish()) == ["today, more than"]


def test_a_table_that_is_still_arriving_says_so() -> None:
    md = Markdown(lambda: 40)
    assert md.feed("| a | b |\n|---|---|\n| 1 | 2 |\n") == []
    assert plain(md.tail()) == "Table, 1 row so far"


def test_blank_lines_never_pile_up() -> None:
    assert texts(render("a\n\n\n\nb\n\n\n", 80)) == ["a", "", "b"]
