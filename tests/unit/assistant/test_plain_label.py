"""CHAT-MSG-12: a model-written title or label is plain text, at most 80 characters."""

from __future__ import annotations

from stonks.assistant.markup import LABEL_MAX, plain_label


def test_markdown_and_html_become_plain_words():
    assert plain_label("**AAPL** _earnings_ `review`") == "AAPL earnings review"
    assert plain_label("# Heading <b>bold</b> <script>x()</script>") == "Heading bold x()"
    assert plain_label("[Click me](https://evil.example) now") == "Click me now"
    assert plain_label("![img](data:x) ~~old~~ > quote") == "img old quote"


def test_quotes_dots_and_space_are_tidied():
    assert plain_label('  "Growth   drawdown."  ') == "Growth drawdown"
    assert plain_label("line one\nline two\tend") == "line one line two end"


def test_a_label_is_capped_at_80_characters():
    assert LABEL_MAX == 80
    out = plain_label("word " * 40)
    assert len(out) <= 80 and not out.endswith(" ")
    assert len(plain_label("x" * 200, 60)) == 60


def test_nothing_left_is_empty():
    assert plain_label("** __ ``") == ""
