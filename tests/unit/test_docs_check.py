"""The docs writing check and the release check of the wiki
(``tools/docs_check.py``, REQ-QUAL-MAINT-7, REQ-API-DOCS-5, REQ-API-DOCS-8)."""

from __future__ import annotations

import json
from pathlib import Path

import click
import pytest

from tools import docs_check as dc

ROOT = Path(__file__).resolve().parents[2]
DASH = "\N{EM DASH}"


def _tree() -> click.Group:
    root = click.Group("stonks")
    root.add_command(click.Command("health", params=[click.Option(["--notify"], is_flag=True)]))
    return root


@pytest.mark.parametrize("dash", [DASH, "&mdash;", "&#8212;", "&#x2014;"])
def test_an_em_dash_fails_with_its_line(dash):
    problems = dc.em_dashes(f"# Page\n\nOne thing {dash} another.\n", "docs/a.md")
    assert [(p.path, p.line) for p in problems] == [("docs/a.md", 3)]


def test_an_en_dash_and_a_hyphen_pass():
    assert dc.em_dashes("Pages 1\N{EN DASH}3, point-in-time.\n", "a.md") == []


def test_a_page_has_one_topic():
    assert dc.top_headings("# One\n\n```bash\n# a comment\n```\n\n## Part\n", "a.md") == []
    assert [p.line for p in dc.top_headings("# One\n\n# Two\n", "a.md")] == [3]
    assert "no top heading" in dc.top_headings("text\n", "a.md")[0].message


def test_the_docs_of_this_repository_pass():
    """The check itself: it fails the build on an em dash in any doc."""
    paths = dc.doc_paths()
    assert {"README.md", "docs/principles.md", "docs/api/rest.md"} <= set(paths)
    assert {"docs/mcp.md", "docs/site/index.html", "docs/site/examples.html"} <= set(paths)
    problems = dc.check_repo()
    assert not problems, "\n".join(map(str, problems))


# ---- The wiki ------------------------------------------------------------------


@pytest.fixture
def repo(tmp_path) -> Path:
    root = tmp_path / "repo"
    for path, text in {
        dc.CONTRACT.as_posix(): json.dumps({"paths": {"/api/jobs/{job_id}/events": {}}}),
        dc.GLOSSARY_SOURCES[0].as_posix(): "x: { term: msg('Value at risk (VaR)') },\n"
        "y: { term: msg(\n  'Trader\\'s lot'\n) },",
        dc.GLOSSARY_SOURCES[1].as_posix(): "",
        "docs/mcp.md": "# MCP",
    }.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return root


def _wiki(tmp_path: Path, **pages: str) -> Path:
    wiki = tmp_path / "wiki"
    wiki.mkdir()
    (wiki / "Glossary.md").write_text("VaR means x. A trader's lot is y.\n", encoding="utf-8")
    for name, text in pages.items():
        (wiki / f"{name}.md").write_text(text, encoding="utf-8")
    return wiki


def _messages(wiki: Path, repo: Path) -> list[str]:
    return [p.message for p in dc.check_wiki(wiki, repo, _tree())]


def test_a_current_wiki_passes(tmp_path, repo):
    wiki = _wiki(
        tmp_path,
        Home="Run `stonks health --notify`. Read `/api/jobs/{id}/events` or `/api/jobs`.\n"
        "See [words](Glossary#var), [MCP](https://github.com/sleousis/Stonks/blob/main/docs/mcp.md)"
        " and [the site](https://example.com/x).\n",
    )
    assert _messages(wiki, repo) == []


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (f"a {DASH} b", "em dash"),
        ("`stonks health --gone`", "has no option `--gone`"),
        ("Call `/api/gone`.", "no route `/api/gone`"),
        ("[old](Old-Page)", "no wiki page `Old-Page`"),
        ("[x](https://github.com/sleousis/Stonks/blob/main/docs/gone.md#a)", "`docs/gone.md`"),
    ],
)
def test_what_went_out_of_date_is_found(tmp_path, repo, text, message):
    found = _messages(_wiki(tmp_path, Home=text), repo)
    assert len(found) == 1 and message in found[0]


def test_a_word_the_wiki_does_not_explain_is_found(tmp_path, repo):
    wiki = _wiki(tmp_path)
    (wiki / "Glossary.md").write_text("Nothing here, not even variance.\n", encoding="utf-8")
    assert len(_messages(wiki, repo)) == 2


def test_the_synced_references_are_left_out(tmp_path, repo):
    assert _messages(_wiki(tmp_path, **{"API-Reference": "/api/gone"}), repo) == []


def test_a_folder_that_is_no_wiki_fails(tmp_path, repo):
    assert "is this a wiki checkout" in _messages(tmp_path, repo)[0]


def test_the_real_glossary_source_is_read():
    terms = dc.glossary_terms((ROOT / s).read_text(encoding="utf-8") for s in dc.GLOSSARY_SOURCES)
    assert len(terms) > 100 and "Paper" in terms


def test_main_exit_codes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(dc, "check_repo", list)
    assert dc.main([]) == 0
    monkeypatch.setattr(dc, "check_wiki", lambda wiki: [dc.Problem("Home.md", 2, "old")])
    assert dc.main(["--wiki", str(tmp_path)]) == 1
    assert "Home.md:2: old" in capsys.readouterr().out


def test_the_wiki_check_is_on_the_release_checklist():
    """REQ-API-DOCS-5."""
    text = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    checklist = text.split("## Releases (owner)", 1)[1].split("\n## ", 1)[0]
    assert "tools.docs_check --wiki" in checklist and "glossary" in checklist
