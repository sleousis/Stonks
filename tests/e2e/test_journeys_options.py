"""Journey for the roadmap 17.6 options research page: a trader opens
Options under Markets, sees that what it starts trades on paper, reads
the chain of AAA.US (generated chains the stack seeds), switches to puts,
draws the payoff of a bull call spread and runs an options backtest. Then
they run a strategy on paper each day and stop it (REQ-LEAD-OPT-1).

Runs on desktop and on a 375px phone, where the chain turns into cards.
"""

from __future__ import annotations

import re

import pyotp
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.test_journeys import enrol
from tests.e2e.ticker_field import add_tickers, ticker_field

pytestmark = pytest.mark.e2e


def _trader(browse, stack, viewport: str) -> Visit:
    person = stack.add_person("trader", f"options-{viewport}@e2e.test", "Options Trader")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    return browse(person)


def test_a_trader_researches_options(browse, stack, viewport):
    v = _trader(browse, stack, viewport)
    page = v.page

    v.open_nav().get_by_role("link", name="Options", exact=True).click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Options research")
    note = page.get_by_role("note").first
    expect(note).to_contain_text("What you start on this page trades on paper.")
    expect(note).to_contain_text("in the Real-money settings of your own portfolio")
    expect(page.get_by_label("Underlying", exact=True)).to_have_value("AAA.US")
    expect(page.get_by_text("Generated chains, not market quotes")).to_be_visible()
    expect(page.get_by_text(re.compile(r"Expiry \d{4}-\d{2}-\d{2}, \d+ days out"))).to_be_visible()
    v.check_page("options")

    # REQ-ADV-OPTVIEW-6: the term structure and skew of the same chain.
    vol = page.locator("app-vol-term-card")
    expect(vol.get_by_role("heading", name=re.compile(r"^Term structure"))).to_be_visible()
    expect(vol.locator("tbody tr").first).to_be_visible()
    expect(vol.get_by_role("img", name=re.compile(r"^Skew for "))).to_be_visible()

    show = page.get_by_role("radiogroup", name="Show calls, puts or both")
    show.get_by_role("radio", name="Put options").click()
    expect(show.get_by_role("radio", name="Put options")).to_have_attribute("aria-checked", "true")

    page.get_by_label("Structure", exact=True).select_option(label="Bull call spread")
    page.get_by_label("Days to expiry").fill("30")
    page.get_by_role("button", name="Draw payoff").click()
    diagram = page.locator("app-payoff-diagram")
    expect(diagram.get_by_role("img")).to_have_attribute(
        "aria-label", re.compile(r"^Bull call spread on AAA\.US: Debit")
    )
    expect(diagram.get_by_text(re.compile(r"^Buy 1 call"))).to_be_visible()
    expect(diagram.get_by_text(re.compile(r"^Sell 1 call"))).to_be_visible()
    # REQ-ADV-OPTVIEW-5: the value today beside the expiry line.
    expect(diagram.get_by_role("list", name="Lines on the chart")).to_contain_text("Today")
    v.check_page("options-payoff")

    backtest = page.locator("app-options-backtest")
    backtest.get_by_label("Strategy", exact=True).select_option("vertical_spread")
    page.get_by_label("Run the validation checks").uncheck()
    page.get_by_role("button", name="Run backtest").click()
    expect(page.get_by_role("heading", name="Vertical spread on AAA.US")).to_be_visible(
        timeout=90_000
    )
    expect(page.get_by_text("never evidence for the strategy")).to_be_visible()
    v.check_page("options-backtest")


def test_a_trader_runs_an_options_strategy_on_paper(browse, stack, viewport):
    person = stack.add_person("trader", f"options-paper-{viewport}@e2e.test", "Paper Options")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    v = browse(person)
    page = v.go("/options")

    # Nothing runs yet, so the form is open.
    runs = page.locator("app-option-runs")
    expect(runs.get_by_role("heading", name="Strategies that run each day")).to_be_visible()
    runs.get_by_label("Strategy", exact=True).select_option("vertical_spread")
    add_tickers(ticker_field(runs, "Underlyings"), ["AAA.US"])
    runs.get_by_role("button", name="Start on paper").click()

    run = runs.locator("app-option-run").first
    expect(run.get_by_role("heading", name=re.compile("^Vertical spread"))).to_be_visible()
    expect(run).to_contain_text("PAPER")
    expect(run).to_contain_text("AAA.US")
    expect(run.get_by_role("link", name="Vertical spread on paper")).to_be_visible()
    v.check_page("options-paper-run")

    run.get_by_role("button", name="Stop", exact=True).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("textbox").fill("Seen enough")
    dialog.get_by_role("button", name="Stop the strategy").click()
    expect(runs.get_by_text("1 stopped strategy")).to_be_visible()
