"""The static sample tour (REQ-LEAD-TRY-4): read-only pages with made-up
data, stamped Sample data, as plain files that never contact an install."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from stonks.accounts.demo import DEMO_INSTRUMENTS, build_demo
from stonks.tour import TOUR_PAGES, build_tour

AS_OF = date(2026, 12, 18)


@pytest.fixture(scope="module")
def tour(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("tour")
    build_tour(out, as_of=AS_OF)
    return out


def _pages(root: Path) -> list[Path]:
    return sorted(root.rglob("*.html"))


def test_every_main_page_is_built_in_english_and_greek(tour: Path):
    for page in TOUR_PAGES:
        assert (tour / page).is_file()
        assert (tour / "el" / page).is_file()
    assert 'lang="en"' in (tour / "index.html").read_text(encoding="utf-8")
    assert 'lang="el"' in (tour / "el" / "index.html").read_text(encoding="utf-8")


def test_every_page_is_stamped_sample_data_and_read_only(tour: Path):
    for path in _pages(tour):
        html = path.read_text(encoding="utf-8")
        greek = path.parent.name == "el"
        assert ("Δείγμα δεδομένων" if greek else "Sample data") in html, path
        assert ("Μόνο ανάγνωση" if greek else "Read only") in html, path
        assert 'class="stamp stamp-sample"' in html, path


def test_no_page_can_contact_anything(tour: Path):
    for path in _pages(tour):
        html = path.read_text(encoding="utf-8")
        low = html.lower()
        assert "<script" not in low, path
        assert "<form" not in low, path
        assert "<iframe" not in low, path
        assert "http://" not in low and "https://" not in low, path
        assert "/api/" not in low, path
        assert "fetch(" not in low, path
        # The browser itself refuses any connection the page might try.
        csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', html)
        assert csp, path
        assert "default-src 'none'" in csp.group(1)
        assert "connect-src" not in csp.group(1)
        assert "form-action 'none'" in csp.group(1)


def test_every_link_is_relative_and_lands_on_a_built_file(tour: Path):
    for path in _pages(tour):
        html = path.read_text(encoding="utf-8")
        for ref in re.findall(r'(?:href|src)="([^"]*)"', html):
            target = ref.split("#", 1)[0]
            if not target:
                continue
            assert not target.startswith(("/", "//")), (path, ref)
            assert ":" not in target, (path, ref)
            assert (path.parent / target).resolve().is_file(), (path, ref)
        fonts = re.findall(r"url\(([^)]+)\)", html)
        assert fonts, path
        for ref in fonts:
            ref = ref.strip("'\"")
            assert not ref.startswith(("/", "//")) and ":" not in ref, (path, ref)
            assert (path.parent / ref).resolve().is_file(), (path, ref)


def test_only_made_up_instruments_appear(tour: Path):
    allowed = {i.ticker for i in DEMO_INSTRUMENTS}
    for path in _pages(tour):
        html = path.read_text(encoding="utf-8")
        for ticker in re.findall(r'class="ticker">([^<]+)<', html):
            assert ticker in allowed, (path, ticker)


def test_the_portfolio_figures_come_from_the_sample_book(tour: Path):
    book = build_demo(seed=1, as_of=AS_OF)
    html = (tour / "portfolio.html").read_text(encoding="utf-8")
    assert f"{book.total_value:,.2f}" in html
    for pos in book.positions:
        assert pos.ticker in html


def test_the_build_is_deterministic(tour: Path, tmp_path: Path):
    build_tour(tmp_path, as_of=AS_OF)
    first = {p.relative_to(tour): p.read_bytes() for p in tour.rglob("*") if p.is_file()}
    second = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert first == second


def test_building_into_a_non_empty_folder_is_refused(tmp_path: Path):
    (tmp_path / "keep.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(FileExistsError):
        build_tour(tmp_path, as_of=AS_OF)
    assert (tmp_path / "keep.txt").read_text(encoding="utf-8") == "mine"


def test_the_tour_works_without_the_brand_fonts(tmp_path: Path):
    build_tour(tmp_path, as_of=AS_OF, fonts_dir=tmp_path / "missing")
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "@font-face" not in html
    assert "Sample data" in html


def test_the_command_writes_the_tour_and_refuses_a_used_folder(tmp_path: Path, capsys):
    from stonks.tour.__main__ import main

    out = tmp_path / "tour"
    assert main(["build", "--out", str(out), "--as-of", "2026-12-18"]) == 0
    assert (out / "index.html").is_file() and (out / "el" / "lab.html").is_file()
    assert main(["build", "--out", str(out)]) == 1
    assert "not empty" in capsys.readouterr().err
