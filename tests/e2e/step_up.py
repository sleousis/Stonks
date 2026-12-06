"""Promote, enable and model swap ask for a fresh second factor on the
server (owner decision STRAT3). The e2e stack lets the sign-in code go
stale after 15 s, so whether the console asks for a fresh code depends on
timing: :func:`post_with_fresh_code` clicks, answers the code dialog when it
appears, and returns the request's successful response."""

from __future__ import annotations

import re
import time
from collections.abc import Callable

from playwright.sync_api import Response, expect

from tests.e2e.conftest import Visit
from tests.e2e.stack import Person


def post_with_fresh_code(
    v: Visit, person: Person, click: Callable[[], None], url: str, *, timeout_s: float = 90
) -> Response:
    """Run ``click``, give a fresh code if the console asks, and return the
    first successful POST whose URL matches the regex ``url``."""
    page = v.page
    v.guard.expect_refusal(403, url, "a stale code asks for a fresh one")
    seen: list[Response] = []

    def on_response(resp: Response) -> None:
        if resp.request.method == "POST" and re.search(url, resp.url.split("?", 1)[0]):
            seen.append(resp)

    page.on("response", on_response)
    try:
        click()
        dialog = page.get_by_role("dialog", name="Confirm it is you")
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            done = next((r for r in seen if r.ok), None)
            if done is not None:
                return done
            if dialog.is_visible():
                dialog.get_by_label("Code from your authenticator app").fill(person.code())
                dialog.get_by_role("button", name="Confirm").click()
                expect(dialog).to_be_hidden()
            page.wait_for_timeout(200)
    finally:
        page.remove_listener("response", on_response)
    statuses = [r.status for r in seen]
    raise AssertionError(f"no successful POST {url}: {statuses}")
