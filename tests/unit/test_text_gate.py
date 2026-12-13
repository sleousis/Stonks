"""The text gate (tools/text_gate.py): dashes, old sign-up claims, principles."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import text_gate

ROOT = Path(__file__).resolve().parents[2]
DASH = "\N{EM DASH}"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "docs" / "requirements").mkdir(parents=True)
    (tmp_path / "docs" / "principles.md").write_text(
        "**P1. One.**\n\n**P12. Twelve.**\n", encoding="utf-8"
    )
    return tmp_path


def problems(repo: Path, file: str, text: str) -> list[tuple[str, int]]:
    path = repo / file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return [(p.rule, p.line) for p in text_gate.check(repo, [file])]


@pytest.mark.parametrize("file", ["docs/guide.md", "docs/api/rest.md", "docs/site/x.html", "A.md"])
def test_an_em_dash_in_the_docs_fails(repo, file):
    """REQ-API-DOCS-8: written and generated pages alike."""
    assert problems(repo, file, f"fine\nnot {DASH} fine\n") == [("dash", 2)]


def test_a_dash_in_code_is_not_the_docs_rule(repo):
    assert problems(repo, "src/x.py", f"# a {DASH} b\n") == []


@pytest.mark.parametrize(
    "text",
    [
        "Stonks is invite-only.",
        "It is invite only",
        "by invitation",
        "for the owner and invited traders",
        "No public sign-up.",
        "there is no public signup",
        "A private group runs it",
        "You help with Stonks, a private research system",
        "An admin creates every account.",
        "Only admins create accounts",
        "Only an admin can add people",
    ],
)
def test_saying_stonks_is_closed_fails(repo, text):
    """REQ-QUAL-MAINT-6."""
    assert problems(repo, "web/src/app/pages/login/login.page.html", text) == [("private", 1)]


def test_a_phrase_split_over_two_lines_is_found(repo):
    assert problems(repo, "docs/a.md", "x\nno public\nsign-up\n") == [("private", 2)]


@pytest.mark.parametrize(
    "text",
    [
        "closed: only admins create accounts",
        "- `closed`: only admins create accounts.",
        "  private group(kind: string) {",
        "a private chat with the bot",
        "private access over the tailnet",
        "invite a friend",
    ],
)
def test_true_sentences_pass(repo, text):
    assert problems(repo, "web/src/a.ts", text) == []


@pytest.mark.parametrize("file", ["CHANGELOG.md", "docs/review/old.md", "web/src/a.spec.ts"])
def test_history_and_specs_may_quote_the_old_words(repo, file):
    assert problems(repo, file, "No public sign-up") == []


def test_a_cited_principle_must_exist(repo):
    """REQ-QUAL-LIFT-7."""
    assert problems(repo, "docs/a.md", "see P1 and P12\nand P49\n") == [("principle", 2)]
    assert problems(repo, "src/a.py", "# (P13)\n") == [("principle", 1)]


@pytest.mark.parametrize("text", ["P190 put", "P95 latency", "AP12", "P99.US", "P-256", "$P7"])
def test_what_only_looks_like_a_principle_passes(repo, text):
    assert problems(repo, "tests/a.py", text) == []


def test_owner_bar_needs_its_meaning_in_the_file(repo):
    file = "docs/requirements/ops.md"
    assert problems(repo, file, "| REQ-OPS-XC-1 | x | OWNER-BAR |\n") == [("principle", 1)]
    assert problems(repo, file, "OWNER-BAR: never crash.\n| x | OWNER-BAR |\n") == []


def test_the_repository_passes():
    assert [str(p) for p in text_gate.check(ROOT)] == []


def test_the_real_principles_are_read():
    assert {1, 12, 41, 49} <= text_gate.principle_numbers(ROOT)
