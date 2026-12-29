"""Insights journeys (roadmap 18.7): a trader opens their own book's
insights, sees the allocation, returns, which strategies agree with each
holding and the snapshot history, then the Risk screen with each measure
against its limit, then what moves together and what a basket would change.
Runs on desktop and on a 375px phone.

Each run uses its own trader with a seeded holding, so the shared trader's
home figures stay as the other journeys expect them.
"""

from __future__ import annotations

import json
from datetime import timedelta

import pyotp
import pytest
from playwright.sync_api import expect

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.users import UserRepository
from stonks.store.state import SqliteState
from tests.e2e.conftest import Visit
from tests.e2e.stack import Person, Stack

pytestmark = pytest.mark.e2e


def _investor(stack: Stack, viewport: str) -> Person:
    """A trader with a second factor, one paper book holding AAA.US and cash."""
    from stonks.security.crypto import SecretBox

    person = stack.add_person("trader", f"insights-{viewport}@e2e.test", "Ivy Investor")
    person.totp_secret = pyotp.random_base32()
    box = SecretBox.from_env(stack.env)
    sealed = box.seal(person.totp_secret.encode(), aad=f"users.totp_secret:{person.user_id}")
    # Before the stack's tick days: a seeded run counts as a real trading
    # run, and the run form refuses a real run dated behind the last one.
    day = stack.market_end - timedelta(days=21)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute(
            "UPDATE users SET totp_secret_enc = ?, mfa_enrolled_at = '2026-01-01' WHERE id = ?",
            [sealed.token, person.user_id],
        )
        user = UserRepository(state).get(person.user_id)
        pid = PortfolioRepository(state).create(Scope.for_user(user), name="Ivy book").id
        for i, (as_of, positions) in enumerate(
            ((day - timedelta(days=7), {}), (day, {"AAA.US": 10.0}))
        ):
            tick_id = f"tick-e2e-insights-{viewport}-{i}"
            state.execute(
                "INSERT INTO tick_runs (id, started_at, finished_at, status) VALUES (?, ?, ?, 'ok')",
                [tick_id, f"{as_of}T21:00:00+00:00", f"{as_of}T21:01:00+00:00"],
            )
            state.execute(
                "INSERT INTO portfolio_snapshots (tick_id, portfolio_id, as_of, taken_at, cash,"
                " positions_json, total_value) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    tick_id,
                    pid,
                    as_of.isoformat(),
                    f"{as_of}T21:00:00+00:00",
                    1000.0,
                    json.dumps(positions),
                    2000.0,
                ],
            )
    return person


def _open(v: Visit, label: str) -> None:
    v.open_nav().get_by_role("link", name=label, exact=True).first.click()


def test_a_trader_reads_insights_on_their_own_book(browse, stack, viewport):
    person = _investor(stack, viewport)
    v = browse(person)
    page = v.page
    _open(v, "Overview")
    expect(page.get_by_role("heading", level=1)).to_have_text("Portfolio overview")

    # REQ-PORT-PNL-22: the seeded shares came with no trade behind them, so
    # they are left over and said in words, never passed off as a gain.
    why = page.locator("app-value-change")
    expect(why.get_by_role("heading", name="Why the value changed")).to_be_visible()
    expect(why.locator("[data-cause=unexplained]")).to_contain_text("No trade, price or cash")
    expect(why.locator(".reasons")).to_contain_text("shares came or went")
    why.get_by_role("radio", name="1W", exact=True).click()
    expect(why.locator(".statement")).to_be_visible()

    alloc = page.locator(".slices")
    expect(alloc).to_contain_text("Equity")
    page.get_by_role("radio", name="Holding", exact=True).click()
    expect(alloc).to_contain_text("AAA.US")

    expect(page.get_by_role("heading", name="Returns", exact=True)).to_be_visible()
    # The monthly returns heatmap, time weighted (13.7).
    months = page.locator("section", has=page.get_by_role("heading", name="Monthly returns"))
    expect(months.locator("caption")).to_contain_text("deposits and withdrawals left out")
    if viewport == "phone":
        # Stacked by year on a phone, so the latest month is never off screen (M11).
        stacked = months.locator(".stacked")
        expect(stacked).to_be_visible()
        expect(stacked).to_contain_text("Year total")
        expect(months.locator("table")).to_be_hidden()
    else:
        expect(months.locator("table")).to_be_visible()
        expect(months.locator("thead")).to_contain_text("Year total")
    agreement = page.locator(".holdings")
    expect(agreement).to_contain_text("AAA.US")
    # NAMES and PB-01: the strategy by name, its view in words, no made-up percent.
    expect(agreement).to_contain_text("Bah aaa agrees. Leans long.")
    expect(agreement).not_to_contain_text("bah_aaa")
    history = page.get_by_role("heading", name="Portfolio history")
    expect(history).to_be_visible()
    expect(page.get_by_text("2 snapshots")).to_be_visible()
    expect(page.get_by_role("heading", name="All portfolios")).to_have_count(0)
    v.check_page("insights")

    page.get_by_role("link", name="Risk", exact=True).click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Risk")
    limits = page.locator(".limits")
    # PB-02: only limits that exist get a row. This stack sets none, so
    # there is no list and one line names them all.
    expect(limits).to_have_count(0)
    against = page.locator("section", has=page.get_by_role("heading", name="Against the limits"))
    # F19: system limits first, then your own, then what nothing limits.
    expect(against).to_contain_text("Not limited by the system: the largest holding")
    expect(against).not_to_contain_text("No limit set")
    expect(page.get_by_role("link", name="Set a stricter limit")).to_be_visible()
    expect(page.get_by_role("heading", name="On a bad day")).to_be_visible()
    expect(page.get_by_text("No risk readings yet")).to_be_visible()
    v.check_page("insights-risk")

    # REQ-BOOKS-TOG-1 and -9: one holding is one bet, then a basket is tried
    # beside it. Nothing is ordered.
    page.get_by_role("link", name="What moves together", exact=True).click()
    expect(page.get_by_role("heading", level=1)).to_have_text("What moves together")
    expect(page.get_by_text("There is 1 holding with a figure")).to_be_visible()
    expect(page.locator("app-risk-ledger")).to_contain_text("AAA.US")
    # The name keeps its width on a phone card too: text in a box of no width
    # is still found by its words.
    who = page.locator("app-risk-ledger tbody th").first.bounding_box()
    assert who and who["width"] > 120, who
    basket = page.locator("app-basket-try")
    basket.get_by_role("combobox", name="Names to try").fill("BBB.US")
    basket.get_by_role("combobox", name="Names to try").press("Enter")
    if viewport == "phone":
        basket.locator("app-ticker-input").get_by_role("button", name="Done").click()
    basket.get_by_label("Amount for BBB.US in USD").fill("500")
    basket.get_by_role("button", name="Compare", exact=True).click()
    change = basket.get_by_role("row", name="Independent bets")
    expect(change.get_by_role("cell").first).to_have_text("1.0")
    expect(basket).to_contain_text("BBB.US")
    expect(basket).to_contain_text("Both sides use the same days")
    expect(basket).to_contain_text("Nothing is ordered.")
    v.check_page("insights-together")


def test_an_admin_sees_totals_across_every_book(browse, stack, viewport):
    v = browse(stack.admin)
    page = v.go("/insights")
    expect(page.get_by_role("heading", level=1)).to_have_text("Portfolio overview")
    page.wait_for_load_state("networkidle")
    # F125: "All portfolios" shows only when there are sums to show. With
    # fewer than three other owners trading real money the sums are held
    # back and the section is left out. Other journeys open portfolios, so
    # either is right; zeros never are.
    heading = page.get_by_role("heading", name="All portfolios")
    if heading.count():
        totals = page.locator("section", has=heading)
        expect(totals).to_contain_text("Paper and real money are never added together.")
        expect(totals).to_contain_text("Admins never see anyone's holdings.")
        expect(totals).not_to_contain_text("$0.00")
    v.check_page("insights-admin")
