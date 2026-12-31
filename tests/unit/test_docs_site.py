"""Static docs site (``docs/site``) and its Pages workflow stay wired up."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SITE = REPO_ROOT / "docs" / "site"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "docs.yml"
CDN = re.compile(r'(?:src|href)="(https://[^"]+)"')


PAGES = [
    "index.html",
    "reference.html",
    "examples.html",
    "rest.html",
    "redoc.html",
    "mcp.html",
    "accessibility.html",
]


@pytest.mark.parametrize("page", PAGES)
def test_pages_exist_and_are_mobile_ready(page):
    html = (SITE / page).read_text(encoding="utf-8")
    assert '<meta name="viewport"' in html


def test_cdn_assets_are_pinned_with_integrity():
    for page in SITE.glob("*.html"):
        html = page.read_text(encoding="utf-8")
        for url in CDN.findall(html):
            if "cdn.jsdelivr.net" not in url:
                continue
            assert re.search(r"@\d+\.\d+\.\d+/", url), f"{page.name}: unpinned {url}"
            tag = html[html.rindex("<", 0, html.index(url)) : html.index(">", html.index(url))]
            assert "integrity=" in tag, f"{page.name}: no SRI for {url}"


def test_pages_load_the_published_json_files():
    assert 'url: "./openapi.json"' in (SITE / "rest.html").read_text(encoding="utf-8")
    assert 'fetch("./mcp-tools.json")' in (SITE / "mcp.html").read_text(encoding="utf-8")


def test_mcp_page_follows_color_scheme():
    assert "prefers-color-scheme: dark" in (SITE / "style.css").read_text(encoding="utf-8")


@pytest.mark.parametrize("page", PAGES)
def test_pages_hold_the_wcag_basics(page):
    """REQ-API-DOCS-10. ``tests/e2e/test_docs_site.py`` runs axe in a browser."""
    html = (SITE / page).read_text(encoding="utf-8")
    assert '<html lang="en">' in html
    # The viewers draw their own heading from the contract's title.
    viewer = page in ("rest.html", "redoc.html")
    levels = [int(n) for n in re.findall(r"<h([1-6])[ >]", html)]
    assert levels.count(1) == (0 if viewer else 1)
    assert all(b - a <= 1 for a, b in zip(levels, levels[1:], strict=False))
    assert all("alt=" in tag for tag in re.findall(r"<img\b[^>]*>", html))
    assert all(
        'role="img"' in tag and "aria-label" in tag for tag in re.findall(r"<svg\b[^>]*>", html)
    )
    if page != "index.html":
        assert 'class="skip" href="#main"' in html and 'id="main"' in html
        assert '<nav class="top" aria-label="Docs">' in html


def test_the_plain_reference_comes_before_the_viewers():
    """The viewers made by others miss WCAG 2.2 AA, so nobody is led to them
    first (REQ-API-DOCS-10)."""
    html = (SITE / "index.html").read_text(encoding="utf-8")
    links = html[html.index('<ul class="links">') : html.index("</ul>")]
    assert re.findall(r'href="([^"]+)"', links)[0] == "reference.html"
    assert "rest.html" not in links and "redoc.html" not in links
    assert 'href="rest.html"' in html and 'href="redoc.html"' in html


def test_every_page_link_exists():
    published = {p.name for p in SITE.iterdir()} | {"openapi.json", "mcp-tools.json", "./"}
    for page in PAGES:
        for href in re.findall(r'href="([^"]+)"', (SITE / page).read_text(encoding="utf-8")):
            if not href.startswith(("https://", "#")):
                assert href.split("#")[0] in published, f"{page}: {href}"


def test_the_accessibility_statement_lists_conformance_gaps_and_a_contact():
    """REQ-QUAL-A11Y-9."""
    html = (SITE / "accessibility.html").read_text(encoding="utf-8")
    for part in ("WCAG) 2.2, level AA", "partially conforms", "Known gaps", "contact the admin"):
        assert part in html
    assert 'href="accessibility.html"' in (SITE / "index.html").read_text(encoding="utf-8")
    assert "/accessibility.html" in (REPO_ROOT / "README.md").read_text(encoding="utf-8")


def test_workflow_regenerates_checks_and_deploys():
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = wf[True]  # YAML 1.1 reads the bare key `on` as True
    assert triggers["push"]["branches"] == ["main"] and "workflow_dispatch" in triggers
    assert wf["concurrency"]["group"] == "pages"
    build = "\n".join(s.get("run", "") for s in wf["jobs"]["build"]["steps"])
    for module in ("stonks.api.openapi", "stonks.api.docs", "stonks.mcp.docs"):
        assert f"uv run python -m {module}" in build
    assert "uv sync --locked" in build and "exit 1" in build
    deploy = wf["jobs"]["deploy"]
    assert deploy["permissions"] == {"pages": "write", "id-token": "write"}
    assert any("deploy-pages" in s.get("uses", "") for s in deploy["steps"])
    wiki = wf["jobs"]["wiki"]
    assert wiki["permissions"] == {"contents": "write"}
    script = wiki["steps"][-1]["run"]
    assert "API-Reference.md" in script and "MCP-Tools.md" in script
