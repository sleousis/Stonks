"""Portfolio journeys in the redesigned console: opening and renaming a
paper portfolio on Profile, the per-portfolio Going live page (every step
listed, My limits), and Stop and resume, on paper and for a portfolio at a
Real money stage.

Each journey runs on desktop and on a phone (the ``viewport`` fixture) with
its own trader, so halts and limits never reach the other journeys.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
from playwright.sync_api import expect

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.users import UserRepository
from stonks.store.state import SqliteState
from tests.e2e.conftest import open_fold
from tests.e2e.stack import ACTIVE_IDS, Person, Stack
from tests.e2e.test_journeys_account import (
    allow_step_up,
    fresh_person,
    sign_in,
    toast,
    wait_until_code_is_stale,
)

pytestmark = pytest.mark.e2e


def _paper_trader(stack: Stack, viewport: str, tag: str) -> tuple[Person, str]:
    """A trader with one paper portfolio that follows a strategy on Paper, so
    Stop trading shows for them (FR-06)."""
    person = fresh_person(stack, "trader", f"{tag}-{viewport}@e2e.test", f"{tag.title()} Trader")
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        user = UserRepository(state).get(person.user_id)
        pid = (
            PortfolioRepository(state)
            .create(
                Scope.for_user(user), name=f"{tag.title()} book {viewport}", initial_cash=50_000
            )
            .id
        )
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
            " paper_days_completed, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'paper', 3, '2026-08-01', '2026-08-01')",
            [f"sub_{tag}_{viewport}", person.user_id, ACTIVE_IDS["AAA.US"], pid],
        )
    return person, pid


def _live_trader(stack: Stack, viewport: str, tag: str) -> tuple[Person, str]:
    """A trader whose broker portfolio sits at Real money, small: written the
    way the stage machine writes it (the change row first, then the stage)."""
    person = fresh_person(stack, "trader", f"{tag}-{viewport}@e2e.test", "Liv Money")
    now = datetime.now(UTC).isoformat()
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        user = UserRepository(state).get(person.user_id)
        pid = (
            PortfolioRepository(state)
            .create(Scope.for_user(user), name=f"Liv real {tag} {viewport}", kind="broker")
            .id
        )
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
            " paper_days_completed, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'approve', 20, '2026-08-01', '2026-08-01')",
            [f"sub_{tag}_{viewport}", person.user_id, ACTIVE_IDS["AAA.US"], pid],
        )
        for frm, to in (("sim_paper", "broker_paper"), ("broker_paper", "live_small")):
            state.execute(
                "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction,"
                " actor, reason, gate_report_json, created_at)"
                " VALUES (?, ?, ?, 'promote', 'test:e2e', 'seeded for e2e', '{}', ?)",
                [pid, frm, to, now],
            )
            state.execute("UPDATE portfolios SET live_stage = ? WHERE id = ?", [to, pid])
    return person, pid


@pytest.fixture
def lift_halts_after(stack):
    """A failed journey must not leave trading halted for the rest."""
    yield
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute(
            "UPDATE risk_halts SET cleared_at = ?, cleared_by = 'test:e2e',"
            " clear_reason = 'e2e cleanup' WHERE cleared_at IS NULL",
            [datetime.now(UTC).isoformat()],
        )


# ---- Portfolio > Portfolios -------------------------------------------------------------


def test_portfolios_opens_and_renames_a_paper_portfolio(browse, stack, viewport):
    person = fresh_person(stack, "trader", f"books-{viewport}@e2e.test", "Bo Oks")
    v = sign_in(browse, person)
    page = v.go("/portfolios")
    panel = page.locator("app-portfolios-panel")
    form = panel.locator("form", has=page.get_by_role("heading", name="New paper portfolio"))

    # A starting amount below 1 is refused before anything is sent.
    form.get_by_label("Starting cash (optional)").fill("0")
    form.get_by_role("button", name="Open portfolio").click()
    expect(form.locator(".error").first).to_be_visible()

    name = f"Side book {viewport}"
    form.get_by_label("Name").fill(name)
    form.get_by_label("Starting cash (optional)").fill("2500")
    form.get_by_role("button", name="Open portfolio").click()
    expect(toast(page, f"Opened {name}")).to_be_visible()
    expect(panel).to_contain_text(name)
    v.check_page("portfolios")

    # Rename sits in the book's row detail, behind its Details button.
    panel.get_by_role("button", name=f"Details for {name}").click()
    panel.get_by_role("button", name=f"Rename {name}").click()
    sheet = page.get_by_role("dialog", name=f"Rename {name}?")
    sheet.get_by_label("New name").fill(f"Renamed book {viewport}")
    sheet.get_by_role("button", name="Rename").click()
    expect(toast(page, f"Renamed {name}")).to_be_visible()
    expect(panel).to_contain_text(f"Renamed book {viewport}")
    listed = v.api("GET", "/api/portfolios").json()
    rows = listed if isinstance(listed, list) else listed["items"]
    assert any(p["name"] == f"Renamed book {viewport}" for p in rows), rows


def test_a_trader_limits_pauses_and_resumes_a_portfolio_with_a_reason(browse, stack, viewport):
    """REQ-ACCT-PF-5, PF-6: from the portfolio's own row, on desktop and phone."""
    person, pid = _paper_trader(stack, viewport, "pausing")
    name = f"Pausing book {viewport}"
    v = sign_in(browse, person)
    page = v.go("/portfolios")
    panel = page.locator("app-portfolios-panel")
    panel.get_by_role("button", name=f"Details for {name}").click()

    panel.get_by_role("button", name=f"Limits of {name}").click()
    sheet = page.get_by_role("dialog", name=f"Limits of {name}")
    sheet.get_by_label("Largest holding").fill("10")
    sheet.get_by_label("Reason").fill("small bets only")
    v.check_page("portfolio limits")
    sheet.get_by_role("button", name="Save").click()
    expect(toast(page, f"Saved the limits of {name}")).to_be_visible()
    expect(sheet).to_be_hidden()
    limits = v.api("GET", f"/api/portfolios/{pid}/risk-limits").json()
    assert limits["mine"] == {"max_weight_per_ticker": 0.1}

    def move(verb: str, done: str) -> None:
        panel.get_by_role("button", name=f"{verb} {name}").click()
        sheet = page.get_by_role("dialog", name=f"{verb} {name}?")
        expect(sheet.get_by_role("button", name=verb)).to_be_disabled()
        sheet.get_by_label("Why").fill("away for a week")
        sheet.get_by_role("button", name=verb).click()
        expect(toast(page, done)).to_be_visible()

    move("Pause", f"Paused {name}")
    expect(panel.locator(".tag", has_text="Paused")).to_be_visible()
    v.check_page("portfolios paused")
    move("Resume", f"Resumed {name}")
    expect(panel.locator(".tag", has_text="Paused")).to_have_count(0)


# ---- Going live ---------------------------------------------------------------------


def test_going_live_lists_every_step_and_saves_my_limits(browse, stack, viewport):
    person, pid = _paper_trader(stack, viewport, "glive")
    v = sign_in(browse, person)
    page = v.go(f"/going-live?portfolio={pid}")
    expect(page.get_by_role("heading", level=1)).to_have_text("Going live")
    steps = page.locator("ol.steps > li")
    # One list with one count: the server's gates and the console's steps (U-15).
    expect(steps).to_have_count(16)
    expect(page.locator(".progress")).to_contain_text("of 16 done")
    expect(page.locator("ol.steps > li[aria-current='step']")).to_have_count(1)
    # Before a broker is linked the broker steps are listed, locked (F34).
    locked = page.locator("ol.steps > li[data-state='locked']")
    expect(locked.first).to_contain_text("Needs a broker")
    expect(locked.first.get_by_role("link")).to_have_count(0)
    expect(page.locator("ol.stages li[aria-current='step']")).to_contain_text("Simulated")
    v.check_page("going-live")

    # My limits: a stricter limit of your own, checked and saved.
    open_fold(page, "limits")
    limits = page.locator("#limits")
    largest = limits.get_by_label("Largest holding")
    largest.fill("not a number")
    limits.get_by_role("button", name="Save limits").click()
    expect(limits.get_by_role("alert")).to_be_visible()
    largest.fill("30")
    limits.get_by_label("Reason").fill("Smaller bets this month")
    limits.get_by_role("button", name="Save limits").click()
    expect(toast(page, "Saved your risk limits.")).to_be_visible()
    page.reload()
    open_fold(page, "limits")
    expect(page.locator("#limits").get_by_label("Largest holding")).to_have_value(
        re.compile(r"^30(\.0+)?$")
    )
    v.check_page("going-live-limits")

    # The old addresses of these settings land here.
    page = v.go("/settings?tab=risk")
    expect(page).to_have_url(re.compile(r"/going-live"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Going live")


def test_old_real_money_settings_address_lands_on_going_live(browse, stack, viewport):
    person, pid = _live_trader(stack, viewport, "liveold")
    v = sign_in(browse, person)
    v.guard.expect_refusal(404, r"/live/account-profile$", "no account profile saved yet")
    v.guard.expect_refusal(422, r"/live/preview$", "no live book to preview yet")
    page = v.go(f"/profile/live/{pid}")
    expect(page).to_have_url(re.compile(rf"/going-live\?portfolio={pid}"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Going live")
    # A portfolio at a broker shows its real-money settings on the same page.
    open_fold(page, "settings")
    expect(page.locator("app-live-stage-card .panel-head")).to_contain_text("Real money")
    expect(page.locator("app-live-settings")).to_be_visible()
    v.check_page("going-live-broker")


# ---- Stop and resume ------------------------------------------------------------------


def test_stop_and_resume_on_paper_needs_no_code_and_no_typed_words(
    browse, stack, viewport, lift_halts_after
):
    person, pid = _paper_trader(stack, viewport, "halt")
    v = sign_in(browse, person)
    allow_step_up(v)
    page = v.go("/ops/halts")
    expect(page.get_by_role("heading", level=1)).to_have_text("Stop and resume")
    expect(page.locator("main")).to_contain_text("Trading is not halted")
    v.check_page("stop-and-resume")

    page.get_by_role("button", name="Stop trading…").click()
    sheet = page.get_by_role("dialog", name="Stop trading")
    expect(sheet.locator("app-mode-stamp")).to_contain_text("PAPER")
    # The reason starts filled in, so stopping is one tap; this one says why.
    expect(sheet.get_by_label("Reason")).to_have_value("Stopped by me.")
    sheet.get_by_label("Reason").fill(f"e2e stop and resume ({viewport})")
    sheet.get_by_role("button", name="Stop trading").click()
    halts = page.get_by_role("list", name="Active halts")
    expect(halts.locator("li")).to_have_count(1)
    expect(halts).to_contain_text(f"e2e stop and resume ({viewport})")
    v.check_page("stop-and-resume-halted")

    # Even with a stale sign-in code, paper asks for none (PORT3).
    wait_until_code_is_stale(v)
    page.reload()
    halts.get_by_role("button", name="Resume trading").click()
    ticket = page.get_by_role("dialog", name="Resume trading?")
    expect(ticket.get_by_role("group", name="Resume trading")).to_contain_text("PAPER")
    # Paper resumes in one tap: no typed words, no reason to type, no code.
    expect(ticket.locator("#resume-typed")).to_have_count(0)
    expect(ticket.locator("#resume-code")).to_have_count(0)
    v.check_page("resume-ticket")
    ticket.get_by_role("button", name="Resume trading").click()
    expect(ticket).to_be_hidden()
    expect(page.locator("main")).to_contain_text("Trading is not halted")
    expect(page.get_by_role("list", name="Active halts")).to_have_count(0)


def test_a_trader_stops_one_strategy_and_resumes_it_on_paper(browse, stack, viewport):
    """PORT5: one strategy in your own portfolios, its exits go on."""
    person, pid = _paper_trader(stack, viewport, "stratstop")
    v = sign_in(browse, person)
    page = v.go("/ops/halts")
    panel = page.locator("app-strategy-stops-panel")
    expect(panel.get_by_role("heading", name="Stopped strategies")).to_be_visible()
    panel.get_by_label("Reason").fill(f"e2e odd fills ({viewport})")
    panel.get_by_role("button", name="Stop this strategy").click()
    dialog = page.locator("dialog[open]")
    expect(dialog).to_contain_text("exits")
    dialog.get_by_role("button", name="Stop this strategy").click()
    stops = panel.get_by_role("list", name="Stopped strategies")
    expect(stops.locator("li")).to_have_count(1)
    expect(stops).to_contain_text(f"e2e odd fills ({viewport})")
    expect(stops).not_to_contain_text(pid)
    v.check_page("strategy-stops")
    listed = v.api("GET", "/api/halts/strategy-stops").json()["items"]
    assert [(s["portfolio_id"], s["real_money"]) for s in listed] == [(pid, False)]

    # Paper: a reason and no code.
    stops.get_by_role("button", name="Resume").click()
    dialog = page.locator("dialog[open]")
    dialog.locator("#confirm-reason").fill("fills look fine")
    dialog.get_by_role("button", name="Resume").click()
    expect(stops).to_have_count(0)
    assert v.api("GET", "/api/halts/strategy-stops").json()["total"] == 0


def test_a_real_money_resume_is_the_live_ticket_with_typed_words(
    browse, stack, viewport, lift_halts_after
):
    person, pid = _live_trader(stack, viewport, "liveresume")
    v = sign_in(browse, person)
    allow_step_up(v)
    v.guard.expect_refusal(404, r"/live/account-profile$", "no account profile saved yet")
    made = v.api(
        "POST",
        "/api/halts/kill",
        data={"scope": "portfolio", "portfolio_id": pid, "reason": f"e2e live stop ({viewport})"},
    )
    assert made.status == 201, made.text()

    page = v.go("/ops/halts")
    halts = page.get_by_role("list", name="Active halts")
    expect(halts).to_contain_text(f"e2e live stop ({viewport})")
    halts.get_by_role("button", name="Resume trading").click()
    ticket = page.get_by_role("dialog", name="Resume trading?")
    group = ticket.get_by_role("group", name="Resume trading")
    expect(group).to_contain_text("LIVE")
    expect(group).to_have_class(re.compile(r"\blive\b"))
    # Real money: the checks, a reason and the typed words before the brass button.
    expect(ticket.get_by_role("heading", name="Checks before resuming")).to_be_visible()
    confirm = ticket.get_by_role("button", name="Resume trading")
    expect(confirm).to_have_class(re.compile(r"\bbtn-live\b"))
    expect(confirm).to_be_disabled()
    ticket.get_by_label("Reason").fill("broker checked by hand")
    ticket.locator("#resume-typed").fill("resume")
    expect(confirm).to_be_disabled()
    ticket.locator("#resume-typed").fill("RESUME TRADING")
    v.check_page("resume-ticket-live")

    # Cancel leaves the halt in place: nothing was sent.
    ticket.get_by_role("button", name="Cancel").click()
    expect(ticket).to_be_hidden()
    expect(halts.locator("li")).to_have_count(1)
    halted = v.api("GET", "/api/halts").json()
    rows = halted if isinstance(halted, list) else halted["items"]
    assert any(h.get("portfolio_id") == pid and not h.get("cleared_at") for h in rows), rows
