"""Text from the model, news and filings never reaches the terminal with
control codes in it, however it is cut into pieces (REQ-API-CLI-22)."""

from __future__ import annotations

import pytest

from stonks.terminal.clean import Cleaner, clean, clean_line

ESC = "\x1b"

NASTY = [
    # (what it is, the raw text, what a person may see)
    ("colour", f"{ESC}[31mred{ESC}[0m", "red"),
    ("clear the screen", f"a{ESC}[2J{ESC}[Hb", "ab"),
    ("window title, ends with BEL", f"a{ESC}]0;owned\x07b", "ab"),
    ("window title, ends with ST", f"a{ESC}]0;owned{ESC}\\b", "ab"),
    ("clipboard write", f"a{ESC}]52;c;ZXZpbA==\x07b", "ab"),
    ("hidden link", f"{ESC}]8;;https://evil.test{ESC}\\bank{ESC}]8;;{ESC}\\", "bank"),
    ("device control string", f"a{ESC}P1$r0m{ESC}\\b", "ab"),
    ("private modes", f"a{ESC}[?1049hb{ESC}[?25l", "ab"),
    ("charset switch", f"a{ESC}(0b", "ab"),
    ("reset", f"a{ESC}cb", "ab"),
    ("8 bit CSI", "a\x9b2Jb", "ab"),
    ("8 bit OSC", "a\x9d0;owned\x9cb", "ab"),
    ("backspaces that rewrite a price", "10\x08\x08900", "10900"),
    ("bell, delete, null", "a\x07b\x7fc\x00d", "abcd"),
    ("direction override", "a\u202eb\u2066c\u2069d", "abcd"),
    ("direction marks", "a\u200eb\u200fc\u061cd", "abcd"),
    ("zero width and byte order mark", "a\u200bb\ufeffc", "abc"),
    ("joiners and hyphens nobody sees", "a\u2060b\u2063c\u00add", "abcd"),
    ("hidden tag letters", "a\U000e0041\U000e0042b", "ab"),
    ("lone surrogate", "a\ud800b", "a\ufffdb"),
]


@pytest.mark.parametrize(
    ("raw", "seen"), [(r, s) for _, r, s in NASTY], ids=[n for n, _, _ in NASTY]
)
def test_control_codes_are_removed(raw: str, seen: str) -> None:
    assert clean(raw) == seen


@pytest.mark.parametrize("raw", [r for _, r, _ in NASTY], ids=[n for n, _, _ in NASTY])
def test_a_code_cut_into_pieces_is_removed_too(raw: str) -> None:
    whole = clean(raw)
    for size in (1, 2, 3):
        cleaner = Cleaner()
        pieces = [cleaner.feed(raw[i : i + size]) for i in range(0, len(raw), size)]
        assert "".join(pieces) == whole


def test_normal_text_stays_as_it_is() -> None:
    text = "Η αξία είναι 1.240,50 €.\n\n| Ticker | Τιμή |\n\tfin 👩‍💻 naïve 日本"
    assert clean(text) == text


def test_a_carriage_return_never_overwrites_the_line() -> None:
    assert clean("Loss 900\rGain 900") == "Loss 900\nGain 900"
    assert clean("one\r\ntwo") == "one\ntwo"
    cleaner = Cleaner()
    assert cleaner.feed("one\r") + cleaner.feed("\ntwo") == "one\ntwo"


def test_line_and_paragraph_separators_are_new_lines() -> None:
    assert clean("a\u2028b\u2029c") == "a\nb\nc"


def test_an_unfinished_code_never_hides_the_next_line() -> None:
    assert clean(f"a{ESC}]0;never closed\nthe risk is high") == "a\nthe risk is high"
    assert clean(f"a{ESC}[31") == "a"


def test_greek_after_a_broken_code_is_kept() -> None:
    assert clean(f"{ESC}[3Αθήνα") == "Αθήνα"


def test_clean_line_is_one_line() -> None:
    assert clean_line(f"Tech\n{ESC}[31m  watch\tlist ") == "Tech watch list"
    assert clean_line("x" * 50, 10) == "x" * 9 + "…"
    assert clean_line(None) == ""
