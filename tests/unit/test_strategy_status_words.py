"""The status words people read and untrusted strategy names
(REQ-STRAT-UI-9, REQ-STRAT-SEC-10)."""

from __future__ import annotations

import pytest

from stonks.app.strategy_names import (
    NAME_MAX_CHARS,
    STATUS_LABELS,
    status_label,
    strategy_display_name,
)


@pytest.mark.parametrize(
    ("code", "label"), [("shadow", "On trial"), ("active", "Approved"), ("retired", "Retired")]
)
def test_every_status_code_has_the_console_word(code, label):
    assert status_label(code) == label
    assert STATUS_LABELS[code] == label


def test_an_approval_by_override_has_its_own_word():
    # U-14: "Approved" means that it passed the approval check.
    assert status_label("active", override=True) == "Approved by override"
    assert status_label("shadow", override=True) == "On trial"


def test_no_status_reads_live():
    # "Live" only means real money at a broker, never a strategy's status.
    assert all("live" not in word.lower() for word in STATUS_LABELS.values())


def test_an_unknown_or_missing_status_has_no_label():
    assert status_label(None) is None
    assert status_label("paused") is None


def test_a_draft_name_is_one_capped_line_without_hidden_characters():
    name = "Mine\u202e\n" + "x" * 300
    shown = strategy_display_name("rule_strategy_0a1b2c3d", draft_name=name)
    assert "\u202e" not in shown and "\n" not in shown
    assert len(shown) <= NAME_MAX_CHARS
    assert shown.startswith("Mine")


def test_markup_in_a_name_is_kept_as_text_for_the_page_to_escape():
    # The API returns text, never HTML: the console escapes on display.
    shown = strategy_display_name("rule_strategy_0a1b2c3d", draft_name="<b>bold</b>")
    assert shown == "<b>bold</b>"
