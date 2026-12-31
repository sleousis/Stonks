"""Journey for REQ-LEAD-LIB-7: from an author's link to a follower's move.

The author opens the newer strategy, names the older one and links them. A
person who follows the older one on paper sees on its page what changed, in
words, moves with one confirmed button and then follows the newer one in the
same portfolio.
"""

from __future__ import annotations

import pyotp
import pytest
from playwright.sync_api import expect

from stonks.app.strategy_access import record_author
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.e2e.stack import Stack
from tests.e2e.test_journeys import enrol

pytestmark = pytest.mark.e2e


def two_versions(stack: Stack, author_id: str, key: str) -> tuple[str, str]:
    """``author_id``'s strategy and a later one with a smaller share, on trial."""
    old, new = f"steady_hold_{key}", f"steadier_hold_{key}"
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        registry = StrategyRegistry(state, stack.data_dir / "artifacts")
        for sid, allocation in ((old, 0.5), (new, 0.2)):
            registry.register(
                BuyAndHold({"ticker": "CCC.US", "allocation": allocation}), [], strategy_id=sid
            )
            record_author(registry, sid, author_id)
    return old, new


def test_a_follower_reads_what_changed_and_moves(browse, stack, viewport):
    people = []
    for who in ("author", "follower"):
        person = stack.add_person("trader", f"{who}-{viewport}@e2e.test", f"The {who}")
        person.totp_secret = pyotp.random_base32()
        enrol(stack, person)
        people.append(person)
    author, follower = people
    old, new = two_versions(stack, author.user_id, viewport)

    f = browse(follower)
    book = f.api("POST", "/api/portfolios", data={"name": "My book", "kind": "simulated"}).json()
    made = f.api(
        "POST",
        "/api/subscriptions",
        data={"strategy_id": old, "mode": "paper", "portfolio_id": book["id"]},
    )
    assert made.ok, made.text()

    a = browse(author)
    page = a.go(f"/strategies/{new}")
    page.get_by_text("Is it a newer version of another strategy of yours?").click()
    page.get_by_label("The older version").select_option(old)
    a.check_touch_targets("version links")
    a.check_page("strategy-version-links")
    page.get_by_role("button", name="Link the versions").click()
    expect(page.get_by_text("It is a newer version of")).to_be_visible()

    page = f.go(f"/strategies/{old}")
    notice = page.get_by_role("group", name="It has a newer version")
    expect(notice).to_contain_text("went from 0.5 to 0.2.")
    f.check_touch_targets("newer version")
    f.check_page("strategy-newer-version")
    notice.get_by_role("button", name="Move to it").click()
    page.get_by_role("dialog").get_by_role("button", name="Move to it").click()
    expect(notice).to_have_count(0)

    follows = f.api("GET", "/api/subscriptions").json()["items"]
    assert {(s["strategy_id"], s["enabled"]) for s in follows} == {(old, False), (new, True)}
    [now] = [s for s in follows if s["enabled"]]
    assert (now["portfolio_id"], now["mode"]) == (book["id"], "paper")
