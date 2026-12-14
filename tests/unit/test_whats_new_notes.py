"""What's new notes (REQ-UX-NEWS-2, -5, -6, -7): the files, the writing
rules and the reminder a pull request gets."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from stonks.whats_new import NOTES_DIR, Note, load_notes, read_note, shipped_notes
from tools import whats_new as rules

GOOD = """
kind = "better"
link = "/orders"

[title]
en = "No double orders"
el = "Καμία διπλή εντολή"

[body]
en = "If your connection drops while you place an order, Stonks won't send it twice."
el = "Αν χαθεί η σύνδεσή σας την ώρα μιας εντολής, το Stonks δεν τη στέλνει δύο φορές."
"""

FILES = sorted(NOTES_DIR.iterdir())


def _write(folder: Path, name: str, text: str = GOOD) -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def _problems(note: Note) -> list[str]:
    return rules.note_problems(note, pages=frozenset({"/orders"}), versions={"1.0.0": "2026-12-05"})


# ---- the shipped notes ---------------------------------------------------------


def test_there_are_notes_and_one_welcomes_people_to_the_first_release():
    assert len(FILES) > 15
    assert [n.date for n in shipped_notes() if n.version == "1.0.0"] == [date(2026, 12, 5)]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_every_shipped_note_follows_the_writing_rules(path):
    assert path.suffix == ".toml"
    assert rules.note_problems(read_note(path)) == []


def test_no_shipped_note_is_skipped():
    assert len(shipped_notes()) == len(FILES)


def test_titles_are_not_used_twice():
    titles = [n.title.en for n in shipped_notes()]
    assert len(titles) == len(set(titles))


# ---- reading files ---------------------------------------------------------------


def test_the_file_name_gives_the_id_and_the_day(tmp_path):
    note = read_note(_write(tmp_path, "2026-12-08-no-double-orders.toml"))
    assert (note.id, note.date) == ("2026-12-08-no-double-orders", date(2026, 12, 8))
    assert (note.kind, note.audience, note.link, note.version) == (
        "better",
        "everyone",
        "/orders",
        None,
    )


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("no-date.toml", GOOD),
        ("2026-12-08-Upper.toml", GOOD),
        ("2026-13-40-bad-day.toml", GOOD),
        ("2026-12-08-own-id.toml", 'id = "x"\n' + GOOD),
        ("2026-12-08-kind.toml", GOOD.replace('"better"', '"shiny"')),
        ("2026-12-08-extra.toml", 'pull = "12"\n' + GOOD),
        ("2026-12-08-no-greek.toml", "\n".join(x for x in GOOD.splitlines() if "el =" not in x)),
        ("2026-12-08-outside.toml", GOOD.replace('"/orders"', '"https://example.com"')),
        ("2026-12-08-double-slash.toml", GOOD.replace('"/orders"', '"//example.com"')),
        ("2026-12-08-bare-host.toml", GOOD.replace('"/orders"', '"//example"')),
        ("2026-12-08-not-toml.toml", "kind = "),
    ],
)
def test_a_wrong_file_is_refused_and_never_breaks_the_page(tmp_path, name, text):
    bad = _write(tmp_path, name, text)
    with pytest.raises(ValueError):
        read_note(bad)
    _write(tmp_path, "2026-12-01-good.toml")
    assert [n.id for n in load_notes(tmp_path)] == ["2026-12-01-good"]


def test_newest_first_with_the_release_on_top_of_its_day(tmp_path):
    _write(tmp_path, "2026-12-05-a-fix.toml", GOOD.replace('"better"', '"fixed"'))
    _write(tmp_path, "2026-12-05-b-new.toml", GOOD.replace('"better"', '"new"'))
    _write(tmp_path, "2026-12-05-z-release.toml", 'version = "1.0.0"\n' + GOOD)
    _write(tmp_path, "2026-12-09-later.toml")
    assert [n.id[8:] for n in load_notes(tmp_path)] == [
        "09-later",
        "05-z-release",
        "05-b-new",
        "05-a-fix",
    ]


def test_an_empty_or_missing_folder_gives_no_notes(tmp_path):
    assert load_notes(tmp_path) == ()
    assert load_notes(tmp_path / "gone") == ()


# ---- the writing rules ---------------------------------------------------------------


def _swapped(tmp_path, old: str, new: str) -> list[str]:
    assert old in GOOD
    return _problems(read_note(_write(tmp_path, "2026-12-05-x.toml", GOOD.replace(old, new))))


def test_a_good_note_has_no_problem(tmp_path):
    assert _problems(read_note(_write(tmp_path, "2026-12-05-x.toml"))) == []


@pytest.mark.parametrize(
    ("old", "new", "says"),
    [
        ("No double orders", "A faster API", "technical word"),
        ("won't send it twice", "won't hit the endpoint twice", "technical word"),
        ("won't send it twice", "won't send it twice, see #123", "pull request number"),
        ("won't send it twice", "reads max_retries", "settings or field name"),
        ("won't send it twice", "changed orders.ts", "file name"),
        ("won't send it twice", "waits; then stops", "semicolon"),
        ("won't send it twice", "profit is guaranteed", "technical word"),
        ("No double orders", "No double orders" * 5, "characters, at most"),
        ("won't send it twice.", "won't. It. Send. Twice.", "sentences, at most"),
        ("No double orders", "No double orders.", "ends with a full stop"),
        ("Καμία διπλή εντολή", "No double orders", "not in Greek"),
        ('"/orders"', '"/nowhere"', "not a page in the menu"),
    ],
)
def test_the_rules_name_each_problem(tmp_path, old, new, says):
    assert any(says in p for p in _swapped(tmp_path, old, new))


def test_everyday_words_that_hold_a_banned_one_are_fine():
    assert rules.text_problems("Your portfolio adds up quickly, and the capital is yours.") == []


def test_a_version_must_be_a_release_of_that_day(tmp_path):
    ok = read_note(_write(tmp_path, "2026-12-05-x.toml", 'version = "1.0.0"\n' + GOOD))
    late = read_note(_write(tmp_path, "2026-12-06-x.toml", 'version = "1.0.0"\n' + GOOD))
    unknown = read_note(_write(tmp_path, "2026-12-05-y.toml", 'version = "9.9.9"\n' + GOOD))
    assert _problems(ok) == []
    assert any("was not released on" in p for p in _problems(late))
    assert any("was not released on" in p for p in _problems(unknown))


def test_the_menu_and_the_changelog_are_read():
    assert {"/", "/orders", "/whats-new"} <= rules.menu_paths()
    assert rules.releases()["1.0.0"] == "2026-12-05"


# ---- the reminder --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("paths", "warns"),
    [
        (["web/src/app/pages/orders/orders.page.ts"], True),
        (["web/src/styles/_tokens.scss"], True),
        (["web/src/app/pages/orders/orders.page.spec.ts"], False),
        (["web/src/app/api/generated/sdk.gen.ts"], False),
        (["src/stonks/app/orders.py", "docs/ui.md"], False),
        (["web/src/app/app.ts", rules.NOTES + "2026-12-08-x.toml"], False),
    ],
)
def test_the_reminder_only_warns(tmp_path, capsys, paths, warns):
    listed = tmp_path / "changed.txt"
    listed.write_text("".join(f"M\t{p}\n" for p in paths), encoding="utf-8")
    assert rules.main(["remind", "--files", str(listed)]) == 0
    assert ("::warning" in capsys.readouterr().out) is warns


def test_the_reminder_never_fails_without_a_list(tmp_path):
    assert rules.main(["remind", "--files", str(tmp_path / "missing.txt")]) == 0


def test_ci_runs_the_reminder_and_cannot_fail_on_it():
    ci = (rules.ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    step = ci.split("- name: Remind about a What's new note", 1)[1].split("\n\n", 1)[0]
    assert "continue-on-error: true" in step
    assert "python3 -m tools.whats_new remind --files" in step


def test_the_check_command_passes_on_the_shipped_notes(capsys):
    assert rules.main([]) == 0
    assert "0 with problems" in capsys.readouterr().out
