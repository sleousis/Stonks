"""The assistant page shell, end to end: the chat list, its search, rename,
pin, delete with Undo and Recently deleted, skills, the header chips and the
page keys. Runs on desktop and on a phone.

Chats are seeded through the API (``POST /api/assistant/conversations``), so
these journeys do not depend on the chat view's composer. The stack serves
the assistant from :mod:`tests.e2e.fake_assistant`, never a model server.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import pyotp
import pytest
from playwright.sync_api import Page, Route, expect

from stonks.assistant.chat_store import ChatStore
from stonks.store.state import SqliteState
from tests.e2e.conftest import Visit
from tests.e2e.stack import Person, Stack

pytestmark = pytest.mark.e2e


# ---- helpers shared by the chat e2e files -----------------------------------


def chat_person(stack: Stack, viewport: str, tag: str, role: str = "trader") -> Person:
    """A fresh person with a second factor, so chats never leak between tests."""
    from stonks.security.crypto import SecretBox

    person = stack.add_person(role, f"{tag}-{viewport}@e2e.test", "Cleo Chat")
    person.totp_secret = pyotp.random_base32()
    box = SecretBox.from_env(stack.env)
    sealed = box.seal(person.totp_secret.encode(), aad=f"users.totp_secret:{person.user_id}")
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute(
            "UPDATE users SET totp_secret_enc = ?, mfa_enrolled_at = '2026-01-01' WHERE id = ?",
            [sealed.token, person.user_id],
        )
    return person


def seed_chat(visit: Visit, title: str) -> str:
    """One stored chat, made through the API as the console would."""
    resp = visit.api(
        "POST",
        "/api/assistant/conversations",
        data=json.dumps({"title": title}),
        headers={"Content-Type": "application/json"},
    )
    assert resp.ok, resp.text()
    return str(resp.json()["id"])


def patch_status(page: Page, change: Callable[[dict[str, Any]], None]) -> None:
    """Serve the real status view with ``change`` applied (states the stack cannot reach)."""

    def handle(route: Route) -> None:
        resp = route.fetch()
        body = resp.json()
        change(body)
        route.fulfill(
            response=resp,
            body=json.dumps(body),
            headers={**resp.headers, "content-type": "application/json"},
        )

    page.route(re.compile(r".*/api/assistant/status(\?.*)?$"), handle)


def open_assistant(visit: Visit, path: str = "/assistant") -> Page:
    page = visit.go(path)
    # On a phone the list is its own screen, hidden until the list button (CHAT-PHONE-1).
    expect(page.get_by_role("heading", name="Chats", include_hidden=True)).to_be_attached()
    return page


def show_list(visit: Visit) -> None:
    """On a phone the list is its own screen behind the list button."""
    if visit.phone:
        visit.page.get_by_role("button", name="Your chats", exact=True).click()
    expect(visit.page.get_by_role("heading", name="Chats")).to_be_visible()


def row_more(page: Page, title: str) -> None:
    page.get_by_role("button", name=f"More for {title}", exact=True).click()


# ---- journeys ---------------------------------------------------------------


def test_list_search_rename_pin(browse, stack, viewport):
    """CHAT-LIST-1, CHAT-LIST-2, CHAT-LIST-7, CHAT-LIST-12."""
    person = chat_person(stack, viewport, "shell-list")
    visit = browse(person)
    seed_chat(visit, "Drawdown in Main")
    seed_chat(visit, "AAPL notes")
    page = open_assistant(visit)
    show_list(visit)
    expect(page.get_by_role("heading", name="Today", level=3)).to_be_visible()

    page.get_by_label("Search chats").fill("drawdown")
    expect(page.get_by_role("button", name=re.compile("^Drawdown in Main"))).to_be_visible()
    expect(page.get_by_role("button", name=re.compile("^AAPL notes"))).to_have_count(0)
    page.get_by_label("Search chats").fill("")

    row_more(page, "AAPL notes")
    page.get_by_role("button", name="Rename", exact=True).click()
    box = page.get_by_label("Chat name")
    box.fill("Apple notes")
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_role("button", name=re.compile("^Apple notes"))).to_be_visible()

    row_more(page, "Apple notes")
    page.get_by_role("button", name="Pin", exact=True).click()
    expect(page.get_by_role("heading", name="Pinned", level=3)).to_be_visible()


def test_delete_undo_and_recently_deleted(browse, stack, viewport):
    """CHAT-LIST-3: delete shows Undo for 10 s; Recently deleted restores."""
    person = chat_person(stack, viewport, "shell-delete")
    visit = browse(person)
    seed_chat(visit, "Throwaway chat")
    page = open_assistant(visit)
    show_list(visit)

    row_more(page, "Throwaway chat")
    page.get_by_role("button", name="Delete", exact=True).click()
    toast = page.get_by_text("Chat deleted.")
    expect(toast).to_be_visible()
    page.get_by_role("button", name="Undo").click()
    expect(page.get_by_role("button", name=re.compile("^Throwaway chat"))).to_be_visible()

    row_more(page, "Throwaway chat")
    page.get_by_role("button", name="Delete", exact=True).click()
    expect(page.get_by_role("button", name=re.compile("^Throwaway chat"))).to_have_count(0)
    page.get_by_role("button", name="Recently deleted").click()
    expect(page.get_by_text("Deleted chats are kept for 7 days.")).to_be_visible()
    page.get_by_role("button", name="Restore").click()
    expect(page).to_have_url(re.compile(r"/assistant/[^/?]+"))


def test_delete_forever_now_in_recently_deleted(browse, stack, viewport):
    """CHAT-LIST-14: Delete forever now asks once, then the chat is gone."""
    person = chat_person(stack, viewport, "shell-purge")
    visit = browse(person)
    seed_chat(visit, "Purge me")
    page = open_assistant(visit)
    show_list(visit)

    row_more(page, "Purge me")
    page.get_by_role("button", name="Delete", exact=True).click()
    expect(page.get_by_role("button", name=re.compile("^Purge me"))).to_have_count(0)
    # the toast comes once the server has the delete; the list is read after it
    expect(page.get_by_text("Chat deleted.")).to_be_visible()
    page.get_by_role("button", name="Recently deleted").click()
    deleted = page.locator("#deleted-list")
    expect(deleted.get_by_text("Purge me")).to_be_visible()
    deleted.get_by_role("button", name="Delete forever now").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text("cannot be restored")).to_be_visible()
    dialog.get_by_role("button", name="Delete forever now").click()
    expect(deleted.get_by_text("Purge me")).to_have_count(0)


def test_message_search_opens_the_chat(browse, stack, viewport):
    """CHAT-LIST-13 and CHAT-LIST-6: no title match offers Search message text."""
    person = chat_person(stack, viewport, "shell-search")
    visit = browse(person)
    seed_chat(visit, "Plain title")
    page = open_assistant(visit)
    show_list(visit)
    page.get_by_label("Search chats").fill("zebra")
    expect(page.get_by_text('No chat titles match "zebra".')).to_be_visible()
    page.get_by_role("button", name="Search message text").click()
    expect(page.get_by_text('No messages match "zebra".')).to_be_visible()


def open_chip(page, viewport: str, chip: str, row: str) -> None:
    """A header chip on desktop. On a phone the header folds its chips into
    one summary chip (spec F17), whose sheet lists the same choices."""
    if viewport == "phone":
        page.get_by_role("button", name=re.compile("^Chat settings: ")).click()
        page.get_by_role("dialog", name="This chat").get_by_role("button", name=row).click()
    else:
        page.get_by_role("button", name=re.compile(chip)).click()


def test_skill_editor_saves_a_version(browse, stack, viewport):
    """CHAT-SKILL-1 and CHAT-SKILL-8: a new skill from the Skill chip."""
    person = chat_person(stack, viewport, "shell-skill")
    visit = browse(person)
    page = open_assistant(visit)
    open_chip(page, viewport, "^Skill: ", "Skill")
    expect(page.get_by_role("heading", name="Built-in")).to_be_visible()
    page.get_by_role("button", name="New skill").click()
    page.get_by_label("Name").fill("Bad Name")
    page.get_by_label("Description").focus()
    expect(
        page.get_by_text("Name: use 1 to 64 lowercase letters, digits or hyphens.")
    ).to_be_visible()
    page.get_by_label("Name").fill("drawdown-review")
    page.get_by_label("Description").fill("Explain a drawdown")
    page.get_by_label("Instructions").fill("Start with the worst day.")
    expect(page.get_by_text("25 of 20,000 characters")).to_be_visible()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Saved drawdown-review, version 1.")).to_be_visible()


def test_share_a_chat_with_a_read_only_link(browse, stack, viewport):
    """CHAT-LIST-9: a viewer reads the shared chat, masked, until it is closed."""
    owner = browse(chat_person(stack, viewport, "shell-share"))
    cid = seed_chat(owner, "Drawdown in DU1234567")
    store = ChatStore(lambda: SqliteState(stack.data_dir / "state.sqlite"))
    asked = store.add_message(cid, "user", "Why did DU1234567 drop?", parent_id=None)
    store.add_message(cid, "assistant", "It **fell** 2% on AAPL.", parent_id=asked)

    page = open_assistant(owner, f"/assistant/{cid}")
    # Desktop has a More chip; a phone's header row names it with the chat's settings.
    page.get_by_role("button", name=re.compile("^(More chat settings|Chat settings: )")).click()
    page.get_by_role("button", name="Share a read-only link").click()
    sheet = page.get_by_role("dialog", name="Share a read-only link")
    tools = sheet.get_by_role("switch", name="Include tool details")
    expect(tools).to_have_attribute("aria-checked", "false")
    sheet.get_by_role("button", name="Make link").click()
    link = sheet.locator("app-one-time-secret code").inner_text()
    assert link.startswith(f"{stack.base_url}/assistant/shared/")
    owner.check_page("share-sheet", live=True)

    viewer = browse(chat_person(stack, viewport, "shell-share-viewer", role="viewer"))
    shared = viewer.go(link.removeprefix(stack.base_url))
    expect(shared.get_by_role("heading", level=1)).to_have_text("Drawdown in *****4567")
    expect(shared.get_by_text("Why did *****4567 drop?")).to_be_visible()
    expect(shared.get_by_text("Tool details are hidden.")).to_be_visible()
    expect(shared.locator("main textarea")).to_have_count(0)
    viewer.check_page("shared-chat")
    viewer.check_touch_targets("shared-chat")

    sheet.get_by_role("button", name="Stop sharing").click()
    expect(page.get_by_text("The link no longer works.")).to_be_visible()
    viewer.guard.expect_refusal(404, "/api/assistant/shared/", "the owner stopped sharing")
    shared.reload()
    expect(shared.get_by_text("This link no longer works.")).to_be_visible()
    expect(shared.get_by_text("Why did *****4567 drop?")).to_have_count(0)


def test_header_chips_open_their_sheets(browse, stack, viewport):
    """CHAT-CONV-23 and CHAT-SAFE-6: the envelope chip explains what it can do."""
    person = chat_person(stack, viewport, "shell-chips")
    visit = browse(person)
    page = open_assistant(visit)
    open_chip(page, viewport, "^What the assistant can do: ", "What the assistant can do now")
    sheet = page.get_by_role("dialog", name="What the assistant can do now")
    expect(sheet).to_be_visible()
    expect(sheet.get_by_text("Never places an order.")).to_be_visible()
    page.keyboard.press("Escape")
    expect(sheet).to_be_hidden()


def test_page_keys(browse, stack, viewport):
    """CHAT-KEY-5 and CHAT-KEY-6: Ctrl+K searches chats, Ctrl+/ lists every key."""
    if viewport == "phone":
        pytest.skip("hardware keys are a desktop journey")
    person = chat_person(stack, viewport, "shell-keys")
    visit = browse(person)
    page = open_assistant(visit)
    page.locator("body").click(position={"x": 5, "y": 5})
    page.keyboard.press("Control+k")
    expect(page.get_by_label("Search chats")).to_be_focused()
    page.keyboard.press("Escape")
    page.locator("body").click(position={"x": 5, "y": 5})
    page.keyboard.press("Control+/")
    expect(page.get_by_role("dialog", name="Keyboard shortcuts")).to_be_visible()
