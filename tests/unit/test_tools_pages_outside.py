"""Which outside page is behind the app (REQ-QUAL-MAINT-5)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from tools import pages_outside as po

TEXT = "# note\n[handbook]\nmatched = 2026-12-01\n\n[deck]\nmatched = 2026-12-05\n"
NOTES = ["2026-12-05-one.toml", "2026-12-06-two-things.toml", "README.md"]


def test_a_page_is_behind_every_note_newer_than_its_day():
    late = po.behind(po.matched_days(TEXT), po.note_days(NOTES))
    assert {k: [slug for _, slug in v] for k, v in late.items()} == {
        "handbook": ["two-things", "one"],
        "deck": ["two-things"],
    }


def test_a_refresh_is_recorded_for_that_page_only():
    text = po.refreshed(TEXT, "handbook", date(2026, 12, 6))
    assert po.matched_days(text) == {"handbook": date(2026, 12, 6), "deck": date(2026, 12, 5)}
    assert text.startswith("# note\n")
    with pytest.raises(ValueError, match="no page named wiki"):
        po.refreshed(TEXT, "wiki", date(2026, 12, 6))


def test_a_record_without_a_day_is_refused():
    with pytest.raises(ValueError, match="deck: matched is a day"):
        po.matched_days("[deck]\nmatched = 'soon'\n")


@pytest.fixture
def places(tmp_path, monkeypatch):
    record, notes = tmp_path / "pages.toml", tmp_path / "notes"
    record.write_text(TEXT, encoding="utf-8")
    notes.mkdir()
    for name in NOTES:
        (notes / name).write_text("", encoding="utf-8")
    monkeypatch.setattr(po, "RECORD", record)
    monkeypatch.setattr(po, "NOTES", notes)
    return record


def test_the_command_only_fails_when_asked_to(places, capsys):
    assert po.main([]) == 0
    assert "deck: last matched on 2026-12-05, changes since: 1" in capsys.readouterr().out
    assert po.main(["--strict"]) == 1
    for name in ("handbook", "deck"):
        po.main(["--refreshed", name])
    assert po.matched_days(places.read_text("utf-8"))["deck"] == datetime.now(UTC).date()
    assert po.main(["--strict"]) == 0


def test_the_record_names_the_three_pages():
    pages = po.matched_days(po.RECORD.read_text(encoding="utf-8"))
    assert set(pages) == {"roadmap", "handbook", "deck"}
    assert all(day <= datetime.now(UTC).date() for day in pages.values())
