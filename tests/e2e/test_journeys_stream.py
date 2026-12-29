"""Intraday engine journey (roadmap 21.3.4): the admin opens the Intraday engine
page from the nav. With no engine it says the engine is turned off and
how an admin turns it on, and the keyboard alone reaches it. Then two
engines report: one running on an always-open market, one silent for ten
minutes. The page shows each with its stream, a feed that went quiet, speed, failed
steps and the alarm. Runs on desktop and on a 375px phone.

The engines are status rows, as an engine process would write them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect

from stonks.engine.monitor import LatencyHistogram
from stonks.engine.status import EngineStatusStore
from stonks.store.state import SqliteState
from stonks.streaming.health import Gap, StreamHealth
from tests.e2e.stack import Stack

pytestmark = pytest.mark.e2e


def _clear_engines(stack: Stack) -> None:
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute("DELETE FROM engine_status")


def _report(stack: Stack, engine_id: str, *, silent_for: timedelta) -> None:
    now = datetime.now(UTC)
    health = StreamHealth(source="replay", state="streaming", bars_written=42, late_ticks=3)
    health.last_event_at = now - timedelta(seconds=2)
    if silent_for:
        health.silent_feeds = ["us"]
        health.add_gap(Gap(now - silent_for, None, "stale", backfilled=False, tickers=("A.US",)))
    lag, orders = LatencyHistogram(), LatencyHistogram()
    for v in (0.03, 0.04, 0.2):
        lag.observe(v)
    orders.observe(0.4)
    store = EngineStatusStore(stack.data_dir / "state.sqlite")
    store.start(engine_id, calendar="24/7", now=now - timedelta(hours=1))
    store.write(
        {
            "engine_id": engine_id,
            "calendar": "24/7",
            "state": "streaming",
            "last_dispatch_at": (now - silent_for).isoformat(),
            "driver": {
                "bar_closes": 40,
                "bars": 80,
                "late_bars": 0,
                "handler_errors": {"decide": 2} if silent_for else {},
            },
            "stream": health.snapshot(),
            "latency": {"dispatch_lag": lag.as_dict(), "event_to_order": orders.as_dict()},
        },
        now=now,
    )


def test_the_admin_watches_the_live_engine(browse, stack, viewport):
    _clear_engines(stack)
    v = browse(stack.admin)
    page = v.page

    # AO-11: with intraday off and no engine, the nav leaves the page out and
    # the page itself is one empty state.
    expect(v.open_nav().get_by_role("link", name="Intraday engine")).to_have_count(0)
    page = v.go("/live")
    expect(page.get_by_role("heading", level=1)).to_have_text("Intraday engine")
    expect(page.get_by_text("The intraday engine is turned off")).to_be_visible()
    # REQ-ADV-XC-8: the way to turn it on is reached and opened by keyboard.
    main = page.get_by_role("main")
    page.get_by_role("button", name="Refresh").focus()
    page.keyboard.press("Tab")
    expect(main.get_by_role("link", name="Open portfolios")).to_be_focused()
    page.keyboard.press("Tab")
    expect(main.get_by_role("link", name="Open System settings")).to_be_focused()
    page.keyboard.press("Enter")
    page.wait_for_url("**/ops/settings")
    page = v.go("/live")
    expect(page.get_by_role("heading", name="Intraday P&L by portfolio")).to_have_count(0)
    v.check_page("live engine, none running")

    _report(stack, f"steady-{viewport}", silent_for=timedelta(0))
    _report(stack, f"quiet-{viewport}", silent_for=timedelta(minutes=10))
    refresh = page.get_by_role("button", name="Refresh")
    refresh.focus()
    page.keyboard.press("Enter")
    # the change is read out in a polite live region (REQ-ADV-XC-8)
    expect(page.get_by_role("main").get_by_role("status").first).to_contain_text("Running")

    steady = page.get_by_role("region", name=f"steady-{viewport}")
    expect(steady).to_contain_text("Running")
    expect(steady).to_contain_text("Connected")
    expect(steady).to_contain_text("Median under 50 ms, 95% under 250 ms")
    expect(steady).to_contain_text("Late prices dropped")

    quiet = page.get_by_role("region", name=f"quiet-{viewport}")
    expect(quiet).to_contain_text("Silent")
    expect(quiet).to_contain_text("Steps that failed")
    expect(quiet).to_contain_text("decide")
    # one feed of the stream is dead while the others go on
    expect(quiet).to_contain_text("No prices right now: US shares.")
    expect(steady).not_to_contain_text("No prices right now")
    expect(page.locator(".banner", has_text="engine needs")).to_be_visible()
    v.check_page("live engine, one silent")
    _clear_engines(stack)
