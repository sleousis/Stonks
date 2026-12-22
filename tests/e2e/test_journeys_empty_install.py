"""A fresh install: nothing is loaded yet (REQ-DATA-SURF-11).

The Data page and the setup guide say there is no data, name the one step
for the person who reads them, and show neither an error nor an empty table.
Runs on its own stack with an empty lake, on desktop and a 375px phone.
"""

from __future__ import annotations

from collections.abc import Iterator

import pyotp
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit, serve_stack
from tests.e2e.stack import Stack
from tests.e2e.test_journeys import enrol

pytestmark = pytest.mark.e2e

PANELS = ("Coverage", "Instruments", "Prices")


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    yield from serve_stack(tmp_path_factory, "empty", seed_market=False, seed_strategies=False)


def _data_page(v: Visit, step: str, not_for_them: str) -> None:
    page = v.go("/data")
    expect(page.locator("app-page-header")).to_contain_text("No daily prices stored yet.")
    for name in PANELS:
        panel = page.locator(
            "app-data-page section", has=page.get_by_role("heading", name=name, level=2)
        )
        expect(panel).to_contain_text(step)
    # The one table lists the scheduled updates, which exist before any data.
    updates = page.locator("app-data-jobs-panel table")
    expect(updates).to_have_count(1)
    expect(updates.locator("tbody tr").first).to_contain_text("Prices")
    expect(page.locator("app-data-page table")).to_have_count(1)
    expect(page.locator("app-error-state")).to_have_count(0)
    expect(page.locator("app-data-page")).not_to_contain_text(not_for_them)
    v.check_page(f"data-empty-{v.person.role if v.person else 'out'}")


def _guide(v: Visit, step: str) -> None:
    page = v.go("/welcome")
    expect(page.get_by_role("note").filter(has_text="No price data yet")).to_contain_text(step)
    expect(page.locator("app-error-state")).to_have_count(0)
    v.check_page(f"welcome-empty-{v.person.role if v.person else 'out'}")


def test_a_trader_is_told_to_ask_an_admin(browse, stack: Stack, viewport):
    v = browse(stack.trader)
    _data_page(v, "Ask an admin to load prices.", "Add a data key")
    _guide(v, "Ask an admin to load prices.")


def test_an_admin_is_told_to_add_a_key_and_load_prices(browse, stack: Stack, viewport):
    v = browse(stack.admin)
    _data_page(v, "Add a data key on the server, then load prices", "Ask an admin to load")
    _guide(v, "Add a data key on the server, then load prices")


def test_today_gives_a_new_person_one_next_step(browse, stack: Stack, viewport):
    """REQ-UX-TODAY-10: no portfolio, no follow and an empty lake."""
    person = stack.add_person("trader", f"first-{viewport}@e2e.test", "First Day")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    v = browse(person)
    page = v.go("/")
    step = page.locator("app-first-use")
    expect(step).to_contain_text("Follow a strategy and its signals show up here.")
    expect(step.get_by_role("link")).to_have_count(1)
    main = page.locator("main")
    expect(main.locator("app-empty-state")).to_have_count(1)
    expect(main.locator("app-error-state, app-partial-note [role=status]")).to_have_count(0)
    expect(main).not_to_contain_text("0.00")
    v.check_page("today-first-use")
    v.guard.assert_clean()
