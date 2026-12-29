"""The public page of a sealed record and the page of its person in a real
browser (REQ-LEAD-PUB-9): English and Greek, a 360 px phone without a
sideways scroll, the console's own accessibility rules in light and dark,
the keyboard, no request to another host, and the line that says the page
is out of date while Stonks is off (REQ-LEAD-PUB-7).

The files come from the publisher itself and are served as a plain web host
would. No figure here belongs to a real person.
"""

from __future__ import annotations

import functools
import http.server
import random
import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from stonks.records.publish.files import IndexLine, person_files, published_files
from stonks.records.publish.person import DeclaredRecord, PersonRecords
from stonks.records.seal import canonical, sha256
from tests.e2e.conftest import run_axe

pytestmark = pytest.mark.e2e

RECORD = "rec_0123456789abcdef"
LABEL = "Slow trend, a record with a label as long as sixty letters"
UPDATED = date(2026, 12, 1)
PHONE = {"width": 360, "height": 740}
DESKTOP = {"width": 1280, "height": 800}
PAGES = (
    "record/index.html",
    "record/index.el.html",
    "paper/index.html",
    "person/index.html",
    "person/index.el.html",
)


def _entries(stage: str, sessions: int) -> list[dict]:
    rng = random.Random(7)
    start = date(2026, 1, 5)
    rows: list[dict] = [
        {"kind": "declare", "declared_on": "2026-01-02", "start_date": start.isoformat()}
    ]
    for i in range(sessions):
        day = start + timedelta(days=i // 5 * 7 + i % 5)
        row = {
            "kind": "session",
            "session": day.isoformat(),
            "return_pct": round(rng.gauss(0.05, 0.9), 6),
            "stage": stage,
            "fills": 1,
            "cash_flows": 0,
        }
        if i == 12:
            row["missing_before"] = [(day - timedelta(days=1)).isoformat()]
        rows.append(row)
    out, before = [], "0" * 64
    for i, row in enumerate(rows):
        entry = {"v": 2, "record": RECORD, "seq": i, "private_hash": "a" * 64,
                 "prev_hash": before, **row}  # fmt: skip
        before = sha256(canonical(entry))
        out.append({**entry, "public_hash": before})
    return out


def write_site(folder: Path) -> None:
    """A year of real money, a short paper record and their person."""
    person = PersonRecords(
        "person_x",
        (
            DeclaredRecord(RECORD, "published", "real_money", False, False, LABEL),
            DeclaredRecord("rec_2", "published", "paper", False, True, "Paper trial"),
            DeclaredRecord("rec_3", "not_published", "real_money", True, True),
            DeclaredRecord("rec_4", "withdrawn", "paper", True, False),
        ),
        UPDATED,
    )
    year = _entries("live_small", 245)
    line = IndexLine("500 large US companies", {e["session"]: 0.04 for e in year[1:]})
    for name, entries, index in (
        ("record", year, line),
        ("paper", _entries("broker_paper", 30), None),
    ):
        for path, content in (
            published_files(LABEL, entries, [], person=person, index=index).as_mapping().items()
        ):
            (folder / name / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / name / path).write_bytes(content)
    (folder / "person").mkdir(exist_ok=True)
    for file in person_files(person):
        (folder / "person" / file.name).write_bytes(file.content)


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture(scope="module")
def host(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    folder = tmp_path_factory.mktemp("public")
    write_site(folder)
    handler = functools.partial(_Quiet, directory=str(folder))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def visit(browser: Browser, host: str) -> Iterator:
    contexts = []

    def go(name: str, size=PHONE, scheme: str = "light", today: date = UPDATED) -> Page:
        context = browser.new_context(viewport=size, color_scheme=scheme)
        contexts.append(context)
        page = context.new_page()
        page.clock.set_fixed_time(datetime(today.year, today.month, today.day, 12, tzinfo=UTC))
        asked: list[str] = []
        faults: list[str] = []
        page.on("request", lambda r: asked.append(r.url))
        page.on("console", lambda m: faults.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: faults.append(str(e)))
        page.goto(f"{host}/{name}")
        page.wait_for_load_state("networkidle")
        others = [u for u in asked if not u.startswith((host, "data:"))]
        assert others == [], f"{name} asked another host"
        assert [f for f in faults if "favicon" not in f and "404" not in f] == []
        return page

    yield go
    for context in contexts:
        context.close()


@pytest.mark.parametrize("name", PAGES)
def test_it_fits_a_phone_and_passes_the_accessibility_check(visit, name):
    for size, scheme in ((PHONE, "light"), (PHONE, "dark"), (DESKTOP, "light")):
        page = visit(name, size, scheme)
        scroll, client = page.evaluate(
            "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
        )
        assert scroll <= client, f"{name} scrolls sideways at {size['width']} px"
        assert run_axe(page) == [], f"{name} {size['width']} px {scheme}"
    lang = "el" if ".el." in name else "en"
    expect(page.locator("html")).to_have_attribute("lang", lang)


@pytest.mark.parametrize("name", PAGES)
def test_every_link_and_fold_is_reached_by_keyboard(visit, name):
    page = visit(name)
    wanted = page.locator("a[href]:visible, summary:visible").count()
    reached = set()
    for _ in range(wanted + 5):
        page.keyboard.press("Tab")
        found = page.evaluate(
            "() => { const e = document.activeElement;"
            " if (!e || !['A', 'SUMMARY'].includes(e.tagName)) return null;"
            " const s = getComputedStyle(e);"
            " return [[...document.querySelectorAll('a[href], summary')].indexOf(e),"
            "         s.outlineStyle]; }"
        )
        if found:
            assert found[1] != "none", f"{name}: no focus ring"
            reached.add(found[0])
    assert len(reached) == wanted


def test_the_other_language_is_one_link_away(visit):
    page = visit("record/index.html")
    page.locator('a[lang="el"]').click()
    expect(page.locator("html")).to_have_attribute("lang", "el")
    page.locator('a[lang="en"]').click()
    expect(page.locator("html")).to_have_attribute("lang", "en")


@pytest.mark.parametrize("name", ["record/index.html", "record/index.el.html"])
def test_it_says_out_of_date_by_itself_after_35_days(visit, name):
    expect(visit(name, today=UPDATED + timedelta(days=34)).locator("#stale")).to_be_hidden()
    late = visit(name, today=UPDATED + timedelta(days=40), scheme="dark")
    expect(late.locator("#stale")).to_be_visible()
    assert run_axe(late) == []
