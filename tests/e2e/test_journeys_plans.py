"""A regular investing plan in the browser, with no broker, on desktop and on
a phone.

- A plan is made, changed and ended from its pages (REQ-LEAD-PLAN-1, -7,
  REQ-LEAD-EASE-2).
- The form says before saving how long a share that costs more than the
  amount takes to save for (REQ-LEAD-BUY-5).
- The plan's page shows a change somebody drafted beside today's terms and
  makes it only when the person says so (REQ-LEAD-EASE-3).
- Its three ways to act, the way to the broker and the replay read on a
  375 px screen, in Greek too (REQ-LEAD-PLAN-3, REQ-LEAD-SIM-1).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.users import UserRepository
from stonks.store.state import SqliteState
from tests.e2e.conftest import Visit
from tests.e2e.stack import Stack
from tests.e2e.test_journeys_account import fresh_person
from tests.e2e.ticker_field import add_tickers, ticker_field

pytestmark = pytest.mark.e2e

BIG = "SPY.US"  # about 400 a share in the canned market


def _language(v: Visit, language: str) -> None:
    """The console in ``language``, for the account and for this browser."""
    assert v.api("PUT", "/api/auth/me/language", data={"language": language}).ok
    v.page.evaluate("l => localStorage.setItem('stonks.language', l)", language)
    v.page.reload()
    expect(v.page.locator("html")).to_have_attribute("lang", language)


def _portfolio(stack: Stack, user_id: str, name: str) -> str:
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        user = UserRepository(state).get(user_id)
        return PortfolioRepository(state).create(Scope.for_user(user), name=name).id


def test_a_trader_makes_a_plan_and_a_draft_waits_for_them(browse, stack, viewport):
    who = fresh_person(stack, "trader", f"plans-{viewport}@example.com", "Pat Plans")
    pid = _portfolio(stack, who.user_id, "Savings")
    v: Visit = browse(who)
    page = v.go("/plans")

    page.get_by_label("Amount each time").fill("100")
    page.locator("#plan-portfolio").select_option(pid)
    add_tickers(ticker_field(page, "Ticker 1"), ["spy.us"])
    preview = page.locator("app-plan-preview")
    expect(preview).to_contain_text(re.compile(r"saves about \d+ months before it buys one"))
    page.get_by_text("Automatic", exact=True).click()
    expect(page.get_by_text("the money and the buys are pretend")).to_be_visible()
    v.check_page("plans-form")
    v.check_touch_targets("plans-form")
    page.get_by_role("button", name="Save plan").click()

    expect(page).to_have_url(re.compile(r"/plans/pln_"))
    expect(page.locator("app-mode-stamp").first).to_have_text(re.compile("PAPER"))
    plan_id = page.url.rsplit("/", 1)[-1]
    terms = v.api("GET", f"/api/plans/{plan_id}").json()["terms"]

    # a draft: nothing changes until the person makes it
    draft = v.api(
        "POST",
        f"/api/plans/{plan_id}/drafts",
        data={"action": "change", "terms": terms | {"amount": 250.0}},
    )
    assert draft.status == 201, draft.text()
    page.reload()
    waits = page.locator("app-plan-drafts")
    expect(waits).to_contain_text("250.00")
    assert v.api("GET", f"/api/plans/{plan_id}").json()["terms"]["amount"] == 100.0
    page.get_by_role("button", name="Change how it works").click()
    change = page.locator("app-plan-change")
    expect(change.get_by_label("Share of the mix")).to_have_value("100")
    v.check_page("plan-page")
    v.check_touch_targets("plan-page")

    waits.get_by_role("button", name="Make this change").click()
    page.get_by_role("dialog").get_by_role("button", name="Make this change").click()
    expect(waits).to_have_count(0)
    assert v.api("GET", f"/api/plans/{plan_id}").json()["terms"]["amount"] == 250.0

    page.get_by_role("button", name="Replay the past").click()
    expect(page.locator("app-plan-replay tbody tr")).to_have_count(2, timeout=30_000)
    v.check_page("plan-replay")
    v.guard.assert_clean()


def test_the_mix_of_a_plan_is_changed_on_its_page(browse, stack, viewport):
    """What a plan stopped buying is swapped there (REQ-LEAD-PLAN-11)."""
    who = fresh_person(stack, "trader", f"mixes-{viewport}@example.com", "Max Mixes")
    pid = _portfolio(stack, who.user_id, "Two of them")
    v: Visit = browse(who)
    made = v.api(
        "POST",
        "/api/plans",
        data={
            "amount": 500,
            "currency": "USD",
            "cadence": "monthly",
            "first_date": stack.market_end.isoformat(),
            "target": {"kind": "mix", "weights": {"AAA.US": 0.6, "CCC.US": 0.4}},
            "acts": "remind",
            "portfolio_id": pid,
        },
    )
    assert made.status == 201, made.text()
    plan_id = made.json()["id"]
    page = v.go(f"/plans/{plan_id}")
    page.get_by_role("button", name="Change how it works").click()
    change = page.locator("app-plan-change")
    change.get_by_role("button", name="Remove ticker 1").click()
    change.get_by_role("button", name="Save the change").click()
    expect(change.get_by_role("alert")).to_contain_text("must add up to 100%")
    v.check_page("plan-mix")
    v.check_touch_targets("plan-mix")
    change.get_by_label("Share of the mix").fill("100")
    expect(change.get_by_role("alert")).to_have_count(0)
    change.get_by_role("button", name="Save the change").click()
    page.get_by_role("dialog").get_by_role("button", name="Save the change").click()
    expect(change).to_have_count(0)
    target = v.api("GET", f"/api/plans/{plan_id}").json()["terms"]["target"]
    assert target == {"kind": "mix", "weights": {"CCC.US": 1.0}}
    v.guard.assert_clean()


def test_a_list_is_marked_by_hand(browse, stack, viewport):
    """A reminder's list on its page: about how many shares, the last price
    and a mark per line, all within reach of a thumb."""
    who = fresh_person(stack, "trader", f"lists-{viewport}@example.com", "Lee Lists")
    pid = _portfolio(stack, who.user_id, "By hand")
    v: Visit = browse(who)
    made = v.api(
        "POST",
        "/api/plans",
        data={
            "amount": 500,
            "currency": "USD",
            "cadence": "monthly",
            "first_date": stack.market_end.isoformat(),
            "target": {"kind": "mix", "weights": {"AAA.US": 0.6, "CCC.US": 0.4}},
            "acts": "remind",
            "portfolio_id": pid,
        },
    )
    assert made.status == 201, made.text()
    plan_id = made.json()["id"]
    due = stack.market_end.isoformat()
    now = datetime.now(UTC).isoformat()
    with SqliteState(stack.data_dir / "state.sqlite") as state, state.transaction():
        state.execute(
            "INSERT INTO invest_plan_dates (plan_id, due_date, owner_id, version, state,"
            " work_date, amount, carried_in, created_at, updated_at, book)"
            " VALUES (?, ?, ?, 1, 'reminded', ?, 500, 0, ?, ?, 'own')",
            [plan_id, due, who.user_id, due, now, now],
        )
        for ticker, shares, price in (("AAA.US", 3, 90.0), ("CCC.US", 4, 45.0)):
            state.execute(
                "INSERT INTO invest_plan_lines (plan_id, due_date, ticker, owner_id, trade_date,"
                " shares, money, price, price_date, status, created_at, updated_at, basis_date)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?)",
                [
                    plan_id,
                    due,
                    ticker,
                    who.user_id,
                    due,
                    shares,
                    shares * price,
                    price,
                    due,
                    now,
                    now,
                    due,
                ],
            )
    page = v.go(f"/plans/{plan_id}")
    dates = page.locator("app-plan-dates")
    expect(dates).to_contain_text("AAA.US")
    v.check_page("plan-list")
    v.check_touch_targets("plan-list")
    dates.get_by_role("button", name="Done").first.click()
    dates.get_by_role("button", name="Save", exact=True).click()
    expect(dates).to_contain_text("Entered by you")
    assert v.api("GET", f"/api/plans/{plan_id}").json()["holdings"] == {"AAA.US": 3}

    # The same page in Greek still fits the screen.
    page.evaluate("() => localStorage.setItem('stonks.language', 'el')")
    page.reload()
    expect(page.locator("#dates-title")).not_to_have_text("Dates so far")
    v.check_page("plan-list-greek")
    v.guard.assert_clean()


def test_a_plan_is_made_changed_and_ended(browse, stack, viewport):
    who = fresh_person(stack, "trader", f"rhythm-{viewport}@example.com", "Rae Rhythm")
    _portfolio(stack, who.user_id, "Rainy day")
    first = (datetime.now(UTC) + timedelta(days=9)).date()
    v: Visit = browse(who)
    page = v.go("/plans")
    expect(page.get_by_role("heading", level=1)).to_have_text("Regular investing")
    expect(page.get_by_text("No plans yet")).to_be_visible()
    page.get_by_label("Amount each time").fill("60")
    page.get_by_label("First date").fill(first.isoformat())
    page.locator("#plan-portfolio").select_option(label="Rainy day")
    add_tickers(ticker_field(page, "Ticker 1"), ["aaa.us"])
    page.get_by_text("Automatic", exact=True).click()
    page.get_by_label("Name").fill("Monthly mix")
    page.get_by_role("button", name="Save plan").click()

    expect(page).to_have_url(re.compile(r"/plans/pln_"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Monthly mix")
    expect(page.get_by_text("What it costs")).to_be_visible()
    # a line that says why it buys nothing stays inside a phone, in Greek too
    expect(page.get_by_text("one share costs more than the money for it")).to_be_visible()
    v.check_page("plan")
    _language(v, "el")
    expect(page.get_by_role("heading", name="Επόμενη ημερομηνία")).to_be_visible()
    v.check_page("plan-el")
    _language(v, "en")
    page.get_by_role("button", name="Change how it works").click()
    change = page.locator("app-plan-change")
    change.get_by_role("radio", name="Weekly").click()
    change.get_by_role("button", name="Save the change").click()
    page.get_by_role("dialog").get_by_role("button", name="Save the change").click()
    expect(change).to_have_count(0)
    plan_id = page.url.rsplit("/", 1)[-1]
    plan = v.api("GET", f"/api/plans/{plan_id}").json()
    assert plan["terms"]["cadence"] == "weekly" and plan["version"] == 2
    assert plan["next"]["due_date"] == first.isoformat()

    page.get_by_role("button", name="End", exact=True).click()
    page.get_by_role("dialog").get_by_role("button", name=re.compile("End")).click()
    expect(page.get_by_text("This plan has ended.")).to_be_visible()
    v.guard.assert_clean()
