"""Journey: a link in a Telegram message and in an email opens the exact
item after sign-in and the second factor (REQ-UX-NAV-13), shows the facts the
message stated (REQ-UX-XAREA-2), and leads to an order ticket that starts
empty (REQ-UX-XAREA-5). Someone else's link says "No access".

This module runs its own stack: a Telegram bot whose sends land in a file
and an SMTP server on loopback (:mod:`tests.e2e.fake_smtp`). The server
process delivers both itself, so the link is the one a person would get.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import RESULTS_DIR, WORKER_SUFFIX, Visit
from tests.e2e.fake_smtp import SmtpSink
from tests.e2e.fake_telegram import LOG_ENV, read_sent
from tests.e2e.stack import (
    DEFAULT_DIST,
    Person,
    Stack,
    build_stack,
    free_port,
    start_server,
    stop_server,
)
from tests.e2e.test_journeys_no_broker import SCHEDULER

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def mail() -> Iterator[SmtpSink]:
    sink = SmtpSink()
    yield sink
    sink.shutdown()
    sink.server_close()


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory, mail: SmtpSink) -> Iterator[Stack]:
    """Overrides the shared stack: links in messages carry this server's own
    address, so the journey opens them as they were sent."""
    dist = Path(os.environ.get("STONKS_E2E_DIST", DEFAULT_DIST))
    if not (dist / "index.html").is_file():
        pytest.fail(f"no built console at {dist}: run `npm ci && npm run build` in web/")
    root = tmp_path_factory.mktemp("notice-links")
    port = free_port()
    built = build_stack(
        root,
        dist=dist,
        env={
            "STONKS_TELEGRAM_BOT_TOKEN": "1:e2e-notice-links",
            LOG_ENV: str(root / "telegram.jsonl"),
            "STONKS_NOTIFY_PUBLIC_BASE_URL": f"http://127.0.0.1:{port}",
            "STONKS_SMTP_HOST": "127.0.0.1",
            "STONKS_SMTP_PORT": str(mail.port),
            "STONKS_SMTP_FROM": "stonks@example.com",
            "STONKS_SMTP_SECURITY": "none",
        },
        scheduler=SCHEDULER,
    )
    start_server(built, port=port)
    try:
        yield built
    finally:
        stop_server(built)
        if built.log_path is not None:
            RESULTS_DIR.mkdir(parents=True, exist_ok=True)
            (RESULTS_DIR / f"server-notice-links{WORKER_SUFFIX}.log").write_bytes(
                built.log_path.read_bytes()
            )


def _wait_for(read: Callable[[], list[str]], name: str, timeout: float = 45.0) -> str:
    """The first message that contains ``name``."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = [text for text in read() if name in text]
        if found:
            return found[0]
        time.sleep(0.25)
    raise AssertionError(f"no message with {name!r}: {read()}")


def _link(text: str) -> str:
    match = re.search(r"https?://\S+", text)
    assert match, text
    return match.group(0)


def _fire_a_price_alert(stack: Stack, admin: Visit, trader: Visit, name: str) -> None:
    """The trader's alert on a level the last close crossed, sent by Telegram
    and email, and the scheduler's check run by the admin."""
    prefs = [
        {"category": "price_alert", "channel": channel, "enabled": True}
        for channel in ("telegram", "email")
    ]
    put = trader.api("PUT", "/api/notifications/preferences", data={"preferences": prefs})
    assert put.ok, put.text()
    bars = trader.api("GET", "/api/charts/AAA.US?limit=2").json()["bars"]
    before, last = bars[-2]["close"], bars[-1]["close"]
    level = round((before + last) / 2, 4)
    condition = "crosses_above" if last > before else "crosses_below"
    made = trader.api(
        "POST",
        "/api/price-alerts",
        data={"condition": condition, "ticker": "AAA.US", "level": level, "name": name},
    )
    assert made.ok, made.text()
    ran = admin.api("POST", "/api/price-alerts/evaluate", data={})
    assert ran.ok and ran.json()["fired"] == 1, ran.text()


def _open_signed_out(v: Visit, url: str, person: Person) -> Page:
    """Open a message's link in a fresh browser: the landing page, the
    password, then the code."""
    page = v.page
    page.goto(url)
    expect(page).to_have_url(re.compile(r"/landing"))
    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill(person.password)
    page.get_by_role("button", name="Sign in").click()
    page.get_by_role("textbox", name="Code").fill(person.code())
    page.get_by_role("button", name="Continue").click()
    return page


def test_a_message_link_opens_its_item_after_sign_in_and_code(browse, stack, mail, viewport):
    name = f"Breakout {viewport}"
    with _state(stack) as state:
        from stonks.telegram.links import LinkStore

        links = LinkStore(state)
        if not state.sql("SELECT 1 FROM telegram_links WHERE user_id = ?", [stack.trader.user_id]):
            code, _ = links.create_code(stack.trader.user_id, minutes=5, actor="test:e2e")
            links.redeem(code, "7171", "tess")
    _fire_a_price_alert(stack, browse(stack.admin), browse(stack.trader), name)

    telegram = _wait_for(
        lambda: [m["text"] for m in read_sent(Path(stack.env[LOG_ENV]))], f"{name}:"
    )
    email = _wait_for(mail.texts, f"{name}:")

    for text in (telegram, email):
        v: Visit = browse()
        page = _open_signed_out(v, _link(text), stack.trader)
        # The exact page and item, and the link's own bookkeeping is gone.
        expect(page).to_have_url(re.compile(r"/charts/AAA\.US\?alert=price\.\d+$"))
        callout = page.locator("app-alert-callout")
        # What the message said, word for word.
        title, _, body = text.strip().partition("\n")
        expect(callout).to_contain_text(title.strip())
        expect(callout).to_contain_text(body.strip().splitlines()[0])
        expect(callout.locator("mark")).to_contain_text(
            re.compile(rf"{name}: (Rises above|Falls below)")
        )
        expect(callout).to_contain_text("Price at the alert")
        expect(callout).to_contain_text("Last close")

    # Place order: the ticker is filled in, the side and the size are not.
    v.check_page("notice-link-chart")
    callout.get_by_role("link", name="Place order").click()
    expect(page).to_have_url(re.compile(r"/orders/new\?"))
    expect(page.locator('app-ticker-input[idprefix="mo-ticker"]')).to_contain_text("AAA.US")
    expect(page.locator(".from-alert")).to_contain_text("Price at the alert")
    expect(
        page.get_by_role("radiogroup", name="Side").locator('[aria-checked="true"]')
    ).to_have_count(0)
    expect(page.locator("#mo-qty")).to_have_value("")
    v.check_page("notice-link-ticket")
    v.guard.assert_clean()

    # The same link for someone it is not about: no access, and no facts.
    other: Visit = browse()
    other.guard.expect_refusal(404, "/api/alert-triggers/")
    page = _open_signed_out(other, _link(email), stack.admin)
    callout = page.locator("app-alert-callout")
    expect(callout).to_contain_text("No access")
    expect(callout).not_to_contain_text(name)
    other.guard.assert_clean()


def _state(stack: Stack):
    from stonks.store.state import SqliteState

    return SqliteState(stack.data_dir / "state.sqlite")
