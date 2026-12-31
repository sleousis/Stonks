"""A statement file turns cash a broker's API lists no deposit for into a
flow, and only what the synced cash bears out (REQ-LEAD-CASH-5)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.app.cash_flows import CashFlowCreate, CashFlowService
from stonks.app.errors import ConflictError, ValidationError
from stonks.app.insights import InsightsService
from stonks.app.portfolio import PortfolioService
from stonks.app.statement_imports import StatementImportRequest, StatementImportService
from stonks.connections.statement_csv import ColumnMapping
from tests.fixtures.plan_world import PlanWorld
from tests.fixtures.synced_book import link, listed, sync

START, END = date(2025, 1, 2), date(2025, 7, 31)
MAPPING = ColumnMapping.model_validate(
    {"date": "Date", "type": "Kind", "symbol": "Symbol", "quantity": "Shares", "price": "Price",
     "amount": "Amount", "currency": "Currency",
     "types": {"BUY": "trade", "DEPOSIT": "deposit"}}
)  # fmt: skip
HEAD = "Date,Kind,Symbol,Shares,Price,Amount,Currency\n"


@pytest.fixture
def world(tmp_path):
    w = PlanWorld(tmp_path, {"AAA.US": lambda i: 40.0}, START, END)
    w.pid = w.portfolio("Broker")  # type: ignore[attr-defined]
    with w.state() as s, s.transaction():
        link(s, w.pid)
        sync(s, w.pid, date(2025, 3, 3), 1_000.0)
        sync(s, w.pid, date(2025, 3, 4), 1_500.0)
        sync(s, w.pid, date(2025, 3, 5), 1_500.0)
    return w


def _body(world, rows: str) -> StatementImportRequest:
    return StatementImportRequest(
        content=HEAD + rows, mapping=MAPPING, portfolio_id=world.pid, filename="s.csv"
    )


def _view(world):
    return InsightsService(world.context, PortfolioService(world.context)).insights(world.pid)


def test_the_brokers_statement_confirms_the_deposit(world) -> None:
    before = _view(world)
    assert [(m.day, m.amount) for m in before.unconfirmed_inflows] == [(date(2025, 3, 4), 500.0)]
    assert before.net_flows == 0.0
    [since] = [r for r in before.pnl if r.period == "inception"]
    assert since.not_final and since.twr == pytest.approx(0.0)

    service = StatementImportService(world.context)
    rows = (
        "2025-03-04,DEPOSIT,,,,500,USD\n"
        "2025-03-04,DEPOSIT,,,,9000,USD\n"
        "2025-03-04,BUY,AAA,1,40,-40,USD\n"
    )
    seen = service.preview(world.me(), _body(world, rows))
    assert (seen.new, seen.skipped) == (1, 2)
    assert "did not move" in (seen.rows[1].reason or "")
    assert "sync brings this row" in (seen.rows[2].reason or "")
    made = service.commit(world.me(), _body(world, rows))
    assert made.rows_added == 1
    after = _view(world)
    assert after.unconfirmed_inflows == [] and after.net_flows == 500.0
    assert after.cash == 1_500.0  # the synced holdings are not rebuilt
    assert len(world.sql("SELECT id FROM portfolio_snapshots")) == 3

    service.undo(world.me(), made.id)
    assert len(world.sql("SELECT id FROM portfolio_snapshots")) == 3
    assert [m.amount for m in _view(world).unconfirmed_inflows] == [500.0]


def test_a_file_the_account_does_not_bear_out_brings_nothing(world) -> None:
    with pytest.raises(ConflictError, match="nothing new"):
        StatementImportService(world.context).commit(
            world.me(), _body(world, "2025-03-04,DEPOSIT,,,,700,USD\n")
        )


def test_a_deposit_the_sync_lists_later_counts_once(world) -> None:
    StatementImportService(world.context).commit(
        world.me(), _body(world, "2025-03-04,DEPOSIT,,,,500,USD\n")
    )
    with world.state() as s, s.transaction():
        listed(s, world.pid, "deposit", date(2025, 3, 4), amount=500.0)
    view = _view(world)
    assert view.net_flows == 500.0 and view.unconfirmed_inflows == []


def test_typing_a_deposit_by_hand_stays_refused(world) -> None:
    body = CashFlowCreate.model_validate(
        {"kind": "deposit", "amount": 500.0, "flow_date": "2025-03-04"}
    )
    with pytest.raises((ConflictError, ValidationError)):
        CashFlowService(world.context).record(world.me(), world.pid, body)
