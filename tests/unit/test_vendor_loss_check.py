"""The written plan for losing EODHD stays whole (REQ-DATA-LOSS-1)."""

from __future__ import annotations

from datetime import date

from tools.vendor_loss_check import PAGE, REPO, calls, check, phases

TEXT = PAGE.read_text(encoding="utf-8")


def test_every_phase_and_call_has_a_row():
    assert {"daily", "news", "edgar"} <= phases(REPO)
    assert {"fetch_prices", "list_symbols"} <= calls(REPO)
    assert check(TEXT, REPO) == []


def test_a_missing_row_and_a_row_of_something_gone_are_named():
    assert check(TEXT.replace("`news`", "`rumours`"), REPO) == [
        "backfill phase news has no row",
        "backfill phase rumours is gone from the code",
    ]
    assert "EODHD call fetch_fx_rates has no row" in check(
        TEXT.replace("`fetch_fx_rates`", "none"), REPO
    )


def test_a_release_needs_a_review_within_a_year():
    text = TEXT.replace("Last reviewed: ", "Last reviewed: 2020-01-01\nwas ")
    assert check(text, REPO, today=date(2020, 12, 31)) == []
    [old] = check(text, REPO, today=date(2021, 1, 2))
    assert "2020-01-01" in old
    assert any("Last reviewed" in p for p in check(TEXT.replace("Last reviewed", "x"), REPO))
