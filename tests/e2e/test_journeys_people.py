"""The people portal (REQ-ACCT-PPL): an admin sees who needs help, opens the
person, reads why in plain words and fixes it there, on desktop and a phone."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from playwright.sync_api import expect

from stonks.store.state import SqliteState
from tests.e2e.conftest import filter_long_table
from tests.e2e.test_journeys_account import (
    allow_step_up,
    answer_step_up_if_asked,
    sign_in,
    toast,
)

pytestmark = pytest.mark.e2e


def _lock_out(stack, email: str) -> None:
    """As many wrong passwords as the stack allows (100), just now."""
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        for _ in range(100):
            state.execute(
                "INSERT INTO login_attempts (email, ip, stage, success, created_at)"
                " VALUES (?, '192.0.2.7', 'password', 0, ?)",
                [email, now],
            )


def test_an_admin_finds_out_why_a_person_cannot_sign_in_and_fixes_it(browse, stack, viewport):
    name = f"Lee {viewport.title()}"
    person = stack.add_person("trader", f"lee-{viewport}@e2e.test", name)
    _lock_out(stack, person.email)

    admin = sign_in(browse, stack.admin)
    allow_step_up(admin)
    admin.guard.expect_refusal(403, r"/api/people/[^/]+/unlock$", "a stale code asks for a new one")
    page = admin.go("/admin/users")
    # The table shows 50 people a page, and other tests add people too.
    filter_long_table(page, person.email)
    row = page.locator("main tr", has_text=person.email)
    expect(row).to_contain_text("Cannot sign in")
    row.get_by_role("link", name=name, exact=True).click()

    expect(page).to_have_url(f"{stack.base_url}/admin/users/{person.user_id}")
    expect(page.get_by_role("heading", level=1)).to_have_text(name)
    locked = page.locator('[data-code="sign_in_locked"]')
    expect(locked).to_contain_text("locked out after too many failed sign-ins")
    expect(page.locator('[data-code="no_authenticator"]')).to_be_visible()
    admin.check_page("person")

    locked.get_by_role("button", name="Unlock").click()
    page.get_by_role("dialog", name=f"Unlock the sign-in of {name}?").get_by_role(
        "button", name="Unlock"
    ).click()
    answer_step_up_if_asked(admin, stack.admin, toast(page, f"{name} can sign in again."))
    expect(locked).to_have_count(0)
