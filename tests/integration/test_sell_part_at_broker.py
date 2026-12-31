"""The part below one share of a holding at a broker whose API sells whole
shares only is marked, so the person sells it there (REQ-LEAD-BUY-10)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.app.portfolio import PortfolioService
from tests.fixtures.plan_world import PlanWorld
from tests.fixtures.synced_book import link, sync

START, END = date(2025, 1, 2), date(2025, 3, 31)
HELD = {"AAA.US": (3.35, 40.0), "BBB.US": (2.0, 40.0), "CCC.US": (0.123456, 40.0)}


@pytest.mark.parametrize(
    ("provider", "parts"),
    [("ibkr", {"AAA.US": 0.35, "CCC.US": 0.123456}), ("etoro", {})],
)
def test_the_part_below_one_share_is_marked(tmp_path, provider, parts) -> None:
    world = PlanWorld(tmp_path, dict.fromkeys(HELD, lambda i: 40.0), START, END)
    pid = world.portfolio("Broker")
    with world.state() as s, s.transaction():
        link(s, pid, provider=provider)
        sync(s, pid, date(2025, 3, 3), 1_000.0, HELD)
    book = PortfolioService(world.context).current(pid)
    assert {p.ticker: p.quantity for p in book.positions} == {t: q for t, (q, _) in HELD.items()}
    marked = {p.ticker: p.sell_at_broker for p in book.positions if p.sell_at_broker}
    assert marked == pytest.approx(parts)
