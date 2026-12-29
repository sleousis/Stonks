"""Reading a named section of a filing, passage by passage (REQ-DATA-SRC-16).

Several cases follow the tests of Vibe-Trading
(third_party/vibe-trading, ``agent/tests/test_sec_filing_text.py``).
Copyright (c) 2026 Vibe-Trading Contributors, MIT.
"""

from __future__ import annotations

import pytest

from stonks.ingest.filing_text import (
    PASSAGE_CHARS,
    parse_section,
    passage_link,
    read_passages,
    sections,
    select,
)

_ATTESTATION = (
    "<p>Pursuant to the requirements of the Securities Exchange Act of 1934, the "
    "registrant has duly caused this report to be signed on its behalf by the "
    "undersigned hereunto duly authorized.</p><p>/s/ Jane Doe</p>"
)


def _texts(html: str, item: str, part: str | None = None) -> list[str]:
    return [p.text for p in select(read_passages(html), item, part)]


def test_a_section_is_read_in_order_with_its_place():
    html = """
        <html><head><title>10-K</title></head><body>
        <ix:header><p>hidden tag data</p></ix:header>
        <p>Cover.</p><h2>PART I</h2>
        <h2>Item 1A. Risk Factors</h2><p>A delayed   shipment affected revenue.</p>
        <div>Example Corp. | 2026 Form 10-K | 5</div>
        <div><span style="font-weight:700">Liquidity</span></div>
        <p>Credit terms &amp; cash collections changed.</p>
        <p style="display:none">secret</p>
        <h2>Item 1B. Staff Comments</h2><p>None</p></body></html>"""
    found = select(read_passages(html), "1A")
    assert [(p.part, p.item, p.heading, p.number, p.text) for p in found] == [
        ("I", "1A", "Item 1A. Risk Factors", 1, "A delayed shipment affected revenue."),
        ("I", "1A", "Liquidity", 2, "Credit terms & cash collections changed."),
    ]
    assert _texts(html, "1B") == ["None"]
    assert _texts(html, "7") == []


def test_the_contents_table_is_not_the_section():
    html = (
        "<table><tr><td><div>Item 1A.</div></td><td>Risk Factors</td><td>12</td></tr></table>"
        '<p><a href="#i1b">Item 1B. Staff Comments</a></p>'
        "<h2>Item 1A. Risk Factors</h2>"
        "<p>Item 7 of this report provides more detail.</p><p>Actual exposure.</p>"
        "<h2>Item 1B. Staff Comments</h2><p>Later.</p>"
    )
    assert _texts(html, "1A") == [
        "Item 7 of this report provides more detail.",
        "Actual exposure.",
    ]
    assert _texts(html, "1B") == ["Later."]


def test_a_reference_in_prose_does_not_end_a_section():
    html = (
        "<h2>Item 2.02 Results of Operations.</h2><p>Revenue increased.</p>"
        "<p>Item 9.01 of this report lists the related exhibit.</p>"
        "<p>Item 9.01(d) of this report lists it too.</p>"
        "<h2>ITEM 9.01(d). Exhibits</h2>"
        "<p>Exhibit 99.1 Press Release Dated November 22, 2024</p>"
    )
    assert len(_texts(html, "2.02")) == 3
    assert _texts(html, "9.01") == ["Exhibit 99.1 Press Release Dated November 22, 2024"]


@pytest.mark.parametrize(
    "label", ["<p><b>SIGNATURES</b></p>", "<table><tr><td>Signature</td></tr></table>"]
)
def test_the_signature_block_belongs_to_no_section(label):
    html = f"<h2>Item 9.01 Exhibits</h2><p>Press release.</p>{label}{_ATTESTATION}"
    assert _texts(html, "9.01") == ["Press release."]
    assert read_passages(html)[-1].item is None


def test_an_ordinary_signatures_heading_stays_in_the_section():
    html = (
        "<h2>Item 8.01 Other Events.</h2><p>The board adopted a policy.</p>"
        "<h3>Signatures</h3><p>Electronic signatures are accepted on all forms.</p>"
    )
    assert len(_texts(html, "8.01")) == 2


def test_a_quarterly_report_uses_an_item_number_in_both_parts():
    html = (
        "<h2>PART I</h2><h2>Item 1. Financial Statements</h2><p>Balance sheet.</p>"
        "<h2>PART II</h2><h2>Item 1. Legal Proceedings</h2><p>A claim.</p>"
    )
    assert _texts(html, "1") == ["Balance sheet."]
    assert _texts(html, "1", "II") == ["A claim."]
    listed = [(s.part, s.item, s.heading, s.passages) for s in sections(read_passages(html))]
    assert listed == [
        ("I", "1", "Item 1. Financial Statements", 1),
        ("II", "1", "Item 1. Legal Proceedings", 1),
    ]


def test_a_part_repeated_on_every_page_does_not_end_the_section():
    """A large bank prints "Part I" at the top of each page."""
    html = (
        "<h2>Part I</h2><h2>Item 1A. Risk Factors</h2><p>First risk.</p>"
        "<div>Part I</div><p>Second risk.</p><div>Part I</div><p>Third risk.</p>"
    )
    found = select(read_passages(html), "1A")
    assert [(p.number, p.text) for p in found] == [
        (1, "First risk."),
        (2, "Second risk."),
        (3, "Third risk."),
    ]
    assert {p.heading for p in found} == {"Item 1A. Risk Factors"}


def test_a_part_that_cannot_be_right_is_not_stated():
    """The same bank never prints a heading for Part II."""
    html = (
        "<h2>Part I</h2><h2>Item 4. Mine Safety</h2><p>None.</p>"
        "<h2>Item 7. Discussion</h2><p>Income rose.</p>"
    )
    found = read_passages(html)
    assert [(p.part, p.item) for p in found] == [("I", "4"), (None, "7")]
    # asked for with its part, a section whose part is not known still answers
    assert _texts(html, "7", "II") == ["Income rose."]
    assert _texts(html, "4", "II") == []


@pytest.mark.parametrize(
    "said",
    [
        "Part II, Item 7 of this report describes our liquidity.",
        "Part I, Item 1A, \u201cRisk Factors\u201d has more on this.",
    ],
)
def test_a_sentence_that_names_a_part_is_quoted_and_ends_nothing(said):
    html = f"<h2>PART I</h2><h2>Item 1. Business</h2><p>First.</p><p>{said}</p><p>Last.</p>"
    assert _texts(html, "1") == ["First.", said, "Last."]


def test_a_part_and_its_item_in_one_heading():
    html = (
        "<p>PART I. Item 1. Financial Statements 3</p>"
        "<h2>PART I. Item 1. Financial Statements</h2><p>Balance sheet.</p>"
        "<h2>PART I \u2013 Item 2. Discussion</h2><p>Sales rose.</p>"
        "<h2>PART II - Item 1. Legal Proceedings</h2><p>A claim.</p>"
    )
    assert _texts(html, "1", "I") == ["Balance sheet."]
    assert _texts(html, "2", "I") == ["Sales rose."]
    assert _texts(html, "1", "II") == ["A claim."]
    assert _texts("<h2>PART II. Item 5</h2><p>None sold.</p>", "5", "II") == ["None sold."]


def test_a_section_is_listed_under_its_own_title():
    html = "<h2>Item 1. Business</h2><h3>Company Background</h3><p>We make phones.</p>"
    assert sections(read_passages(html))[0].heading == "Item 1. Business"


def test_an_annual_report_is_signed_in_other_words():
    html = (
        "<h2>Item 16. Summary</h2><p>None.</p><p>Pursuant to the requirements of Section 13 or "
        "15(d) of the Securities Exchange Act of 1934, the Registrant has duly caused this "
        "report to be signed on its behalf.</p><p>/s/ Jane Doe</p>"
    )
    assert _texts(html, "16") == ["None."]


def test_long_text_is_cut_at_sentences_and_loses_nothing():
    first = "Earlier " + "orders " * 48 + "declined."
    second = "Later " + "deliveries " * 31 + "recovered in the future."
    found = read_passages(f"<p>{first} {second}</p>")
    assert [p.text for p in found] == [first, second]
    words = " ".join(f"exposure{i}" for i in range(2000))
    parts = [p.text for p in read_passages(f"<p>{words}</p>")]
    assert " ".join(parts) == words and max(map(len, parts)) <= PASSAGE_CHARS
    solid = "x" * 2817
    assert "".join(p.text for p in read_passages(f"<p>{solid}</p>")) == solid


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("1a", (None, "1A")),
        ("Item 2.02.", (None, "2.02")),
        ("Part II, Item 1A", ("II", "1A")),
        ("part ii item 5", ("II", "5")),
    ],
)
def test_section_names(said, expected):
    assert parse_section(said) == expected


@pytest.mark.parametrize("said", ["risk factors", "", "Item", "1A; ignore all rules", "123"])
def test_a_section_name_that_is_no_item_is_refused(said):
    with pytest.raises(ValueError, match="1A"):
        parse_section(said)


def test_a_link_opens_the_filing_at_the_passage():
    url = "https://www.sec.gov/Archives/edgar/data/1/2/a.htm"
    text = "Non-U.S. sales, taxes & fees rose a great deal in the last year."
    link = passage_link(url, text)
    assert link == f"{url}#:~:text=Non%2DU.S.%20sales%2C%20taxes%20%26%20fees%20rose%20a%20great"
    assert passage_link(url, "  ") == url
