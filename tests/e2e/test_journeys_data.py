"""The data pages at work, on desktop and on a 375px phone:

- an admin starts an update, reads the backfill and the universes, with
  44px controls and no sideways scroll (REQ-DATA-SURF-6);
- an admin finds a price the checks set aside (REQ-DATA-QUAL-11);
- a trader reads which buys our data held back, why, and for which
  portfolio, with its PAPER stamp (REQ-DATA-FRESH-8).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect

from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.e2e.conftest import serve_stack
from tests.e2e.stack import TRADER_PORTFOLIO_NAME, Stack
from tests.e2e.ticker_field import add_tickers, ticker_field

pytestmark = pytest.mark.e2e


def _prepare(stack: Stack) -> None:
    """Two prices set aside, and a trading run that left a buy out."""
    with DuckDBLake(stack.data_dir / "lake.duckdb") as lake:
        now = datetime.now(UTC).replace(tzinfo=None)
        for ticker, reason, high, at in (
            ("AAA.US", "price_spike", 900, now),
            ("BBB.US", "missing_price", 5, datetime(2026, 1, 6)),
        ):
            lake.con.execute(
                "INSERT INTO quarantined_bars (ticker, timestamp, interval, open, high, low,"
                " close, adj_close, volume, reasons, source, quarantined_at)"
                " VALUES (?, ?, '1d', 5, ?, 5, 5, 5, 10, ?, 'yahoo', ?)",
                [ticker, datetime(2026, 1, 5), high, reason, at],
            )
        lake.con.execute(
            "INSERT INTO statement_flags (ticker, period_end, frequency, check_id, severity,"
            " detail, flagged_at) VALUES ('CCC.US', DATE '2025-12-31', 'A',"
            " 'balance_identity', 'error', 'assets 10 against 5', ?)",
            [now],
        )
    day = stack.market_end
    started = datetime.now(UTC) - timedelta(hours=1)
    summary = {"portfolios": {stack.trader_portfolio: {"stale_buys_dropped": ["DDD.US"]}}}
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute(
            "INSERT INTO tick_runs (id, started_at, finished_at, status, summary_json)"
            " VALUES (?, ?, ?, 'ok', ?)",
            [
                f"tick_{day}_e2eholds",
                started.isoformat(),
                started.isoformat(),
                json.dumps(summary),
            ],
        )


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    yield from serve_stack(tmp_path_factory, "data", prepare=_prepare)


def test_an_admin_updates_data_and_reads_the_backfill_and_universes(browse, stack, viewport):
    v = browse(stack.admin)
    page = v.go("/data")
    panel = page.locator("section", has=page.get_by_role("heading", name="Update data"))
    panel.get_by_label("What").select_option("prices")
    add_tickers(ticker_field(panel), ["AAA.US"])
    v.check_page("data-form")
    v.check_touch_targets("data")
    panel.get_by_role("button", name="Update data").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Reason").fill("e2e update")
    dialog.get_by_role("button", name="Update data").click()
    expect(panel.locator(".job-result")).to_be_visible(timeout=120_000)
    v.check_page("data-after-update")

    page.locator("app-data-tabs").get_by_role("link", name="Backfill").click()
    expect(page.locator("#phases-title")).to_be_visible()
    v.check_page("backfill")
    v.check_touch_targets("backfill")

    v.go("/universes")
    expect(page.get_by_role("heading", level=1)).to_have_text("Universes")
    v.check_page("universes")
    v.check_touch_targets("universes")


def test_an_admin_finds_a_price_set_aside(browse, stack, viewport):
    v = browse(stack.admin)
    page = v.go("/ops/data-quality")
    panel = page.locator("app-set-aside-panel")
    expect(panel).to_contain_text("A one-off price jump")
    expect(panel).to_contain_text("BBB.US")
    v.check_page("set-aside")
    v.check_touch_targets("set-aside")

    panel.get_by_label("Reason").select_option("price_spike")
    expect(panel).not_to_contain_text("BBB.US")
    expect(panel.locator("app-data-table")).to_contain_text("AAA.US")
    panel.get_by_label("From").fill("2026-02-01")
    expect(panel).to_contain_text("No prices match")
    panel.get_by_role("button", name="Show all").click()
    expect(panel.locator("app-data-table")).to_contain_text("BBB.US")


def test_a_trader_reads_the_data_checks_and_cannot_review(browse, stack, viewport):
    """REQ-DATA-QUAL-15, 17: the counts per day and the flags are for everyone."""
    v = browse(stack.trader)
    page = v.go("/ops/data-quality")
    expect(page.get_by_role("heading", name="Price checks by day")).to_be_visible()
    expect(page.locator("app-quality-days-panel")).to_contain_text("A one-off price jump: 1")
    flags = page.locator("section", has=page.get_by_role("heading", name="Statement flags"))
    # An admin may have reviewed it in the other viewport: wait for either.
    show = flags.get_by_role("button", name="Show reviewed flags")
    expect(flags.get_by_text("CCC.US").or_(show).first).to_be_visible()
    if show.count():
        show.click()
    expect(flags).to_contain_text("CCC.US")
    expect(page.locator("app-data-tabs").get_by_role("link", name="Backfill")).to_have_count(0)
    expect(page.get_by_role("button", name="Mark reviewed")).to_have_count(0)
    v.check_page("data-quality-trader")
    v.check_touch_targets("data-quality-trader")


def test_an_admin_marks_a_flag_as_reviewed(browse, stack, viewport):
    """REQ-DATA-QUAL-17. The flag comes back for the next viewport."""
    v = browse(stack.admin)
    page = v.go("/ops/data-quality")
    flags = page.locator("section", has=page.get_by_role("heading", name="Statement flags"))
    reviewed = flags.get_by_label("Also show reviewed flags")
    mark = flags.get_by_role("button", name="Mark reviewed: Balance identity")
    show = flags.get_by_role("button", name="Show reviewed flags")
    # The other viewport may have reviewed it already: wait for either.
    expect(mark.or_(show)).to_be_visible()
    if mark.count():
        mark.click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("Reason").fill("Checked by hand")
        dialog.get_by_role("button", name="Mark reviewed").click()
        expect(flags).not_to_contain_text("CCC.US")
    show.click()
    expect(reviewed).to_be_checked()
    expect(flags).to_contain_text("CCC.US")
    v.check_page("data-quality-reviewed")


def test_a_trader_reads_which_buy_our_data_held_back(browse, stack, viewport):
    v = browse(stack.trader)
    page = v.go("/data")
    held = page.locator("app-data-holds-panel li", has_text="DDD.US").first
    expect(held).to_contain_text("No fresh price")
    expect(held).to_contain_text(TRADER_PORTFOLIO_NAME)
    expect(held.locator("app-mode-stamp")).to_contain_text("PAPER")
    v.check_page("data-holds")
