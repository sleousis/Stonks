"""Each ended month of a live portfolio checked against the broker's
statement in the end-of-day check (REQ-LEAD-SEAL-7). A real state DB and
``FakeIbGateway``. No network."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

import pytest
from typer.testing import CliRunner

from stonks.execution.drift import BrokerStatement, StatementCash, StatementExecution
from stonks.production.live.broker_month import answer_flow, month_label, month_marks
from stonks.production.live.settings import LiveSettings, ReconcileSettings
from tests.fakes.ib_gateway import FakeIbGateway
from tests.integration.test_live_checks import CID, PF, TUE, ib_broker
from tests.integration.test_live_checks_cash import TUE_EOD, buy_tuesday, eod

# TUE is 2026-09-29: the first end-of-day check of October looks at September.
OCT_EOD = datetime(2026, 10, 1, 20, 30, tzinfo=TUE.tzinfo)
NOV_EOD = datetime(2026, 11, 2, 21, 30, tzinfo=TUE.tzinfo)
SETTINGS = LiveSettings(reconcile=ReconcileSettings(compare_cash=False, compare_statement=False))


@pytest.fixture
def gw():
    return FakeIbGateway()


@pytest.fixture(autouse=True)
def opened_in_september(state):
    state.execute(
        "UPDATE portfolios SET created_at = '2026-09-01T00:00:00+00:00' WHERE id = ?", [PF]
    )


def september(*executions, cash=(), end=date(2026, 10, 1)):
    return BrokerStatement(
        account_id="DU1234567",
        from_date=date(2026, 9, 1),
        to_date=end,
        executions=tuple(executions),
        cash=tuple(cash),
    )


def ours(exec_id, *, qty=10.0, price=200.0, commission=1.0):
    return StatementExecution(
        exec_id=exec_id,
        quantity=qty,
        symbol="AAPL",
        order_ref=CID,
        trade_date=TUE.date(),
        cash=-qty * price,
        commission=commission,
        commission_currency="USD",
    )


def bought(state, gw, **kw):
    """Stonks bought AAPL on Tuesday 29 September and that day's end-of-day
    check booked the fill. Returns the broker and the execution id."""
    broker = ib_broker(state, gw, now=TUE_EOD)
    exec_id = buy_tuesday(state, gw, broker, **kw)
    eod(state, broker, TUE_EOD, settings=SETTINGS)
    return broker, exec_id


def record_deposit(state, day="2026-09-02", amount=5000.0):
    state.execute(
        "INSERT INTO portfolio_cash_flows (portfolio_id, flow_date, kind, amount, created_at,"
        " created_by) VALUES (?, ?, 'deposit', ?, 'x', 'x')",
        [PF, day, amount],
    )


def test_a_month_that_matches_is_marked_checked(state, gw):
    broker, exec_id = bought(state, gw)
    record_deposit(state)
    deposit = StatementCash(kind="deposit", amount=5000.0, date=date(2026, 9, 2))

    result = eod(
        state,
        broker,
        OCT_EOD,
        settings=SETTINGS,
        statements=lambda: [september(ours(exec_id), cash=[deposit])],
    )
    assert result.status == "clean"
    assert result.report.summary["months"] == {
        "status": "ok",
        "months": {"2026-09": "Checked against the broker"},
    }
    [mark] = month_marks(state, PF)
    assert (mark.month, mark.status) == ("2026-09", "checked")
    assert dict(mark.compared) == {
        "fills": 1,
        "fees": 1,
        "dividends": 0,
        "cash_flows": 1,
        "unclaimed_flows": 0,
    }


def test_a_month_that_differs_says_how_many_items_and_never_halts(state, gw):
    broker, exec_id = bought(state, gw, commission=1.0)
    record_deposit(state)

    result = eod(
        state,
        broker,
        OCT_EOD,
        settings=SETTINGS,
        statements=lambda: [september(ours(exec_id, commission=1.5))],
    )
    assert result.status == "clean"
    [mark] = month_marks(state, PF)
    assert mark.status == "differs"
    assert sorted(d.kind for d in mark.differences) == ["cash_flow", "fee"]
    assert month_label(mark) == "2 items differ from the broker's statement"


def test_a_month_is_stored_again_only_when_its_result_changes(state, gw):
    broker, exec_id = bought(state, gw)
    short = september(ours(exec_id), end=date(2026, 9, 20))
    full = september(ours(exec_id))

    eod(state, broker, OCT_EOD, settings=SETTINGS, statements=lambda: [short])
    eod(state, broker, OCT_EOD + timedelta(days=1), settings=SETTINGS, statements=lambda: [short])
    assert [m.status for m in month_marks(state, PF)] == ["waiting"]
    eod(state, broker, NOV_EOD, settings=SETTINGS, statements=lambda: [full])

    rows = state.sql("SELECT month, status FROM broker_month_checks ORDER BY id")
    assert [tuple(r) for r in rows] == [
        ("2026-09", "waiting"),
        ("2026-09", "checked"),
        ("2026-10", "waiting"),
    ]
    assert [(m.month, m.status) for m in month_marks(state, PF)] == [
        ("2026-10", "waiting"),
        ("2026-09", "checked"),
    ]


def test_the_marks_cannot_be_changed_or_deleted(state, gw):
    broker, exec_id = bought(state, gw)
    eod(state, broker, OCT_EOD, settings=SETTINGS, statements=lambda: [september(ours(exec_id))])
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        state.execute("UPDATE broker_month_checks SET status = 'checked'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        state.execute("DELETE FROM broker_month_checks")


def test_a_failing_month_check_never_fails_the_end_of_day_check(state, gw, monkeypatch):
    broker, exec_id = bought(state, gw)

    def broken(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr("stonks.production.live.broker_month.check_closed_months", broken)
    result = eod(
        state, broker, OCT_EOD, settings=SETTINGS, statements=lambda: [september(ours(exec_id))]
    )
    assert result.status == "clean"
    note = result.report.summary["months"]
    assert note["status"] == "failed" and "disk full" in note["error"]


def test_the_month_check_can_be_turned_off(state, gw):
    broker, exec_id = bought(state, gw)
    off = LiveSettings(
        reconcile=ReconcileSettings(
            compare_cash=False, compare_statement=False, monthly_check=False
        )
    )
    calls = []

    def read():
        calls.append(1)
        return [september(ours(exec_id))]

    result = eod(state, broker, OCT_EOD, settings=off, statements=read)
    assert "months" not in result.report.summary and calls == []
    assert month_marks(state, PF) == []


def test_the_cli_lists_the_marks(state, gw, monkeypatch):
    from stonks import cli_reconcile

    broker, exec_id = bought(state, gw)
    own = StatementCash(kind="deposit", amount=750.0, date=date(2026, 9, 8))
    report = september(ours(exec_id), cash=[own])
    eod(state, broker, OCT_EOD, settings=SETTINGS, statements=lambda: [report])

    class Kept:
        """The test's state, left open when the command closes it."""

        def __getattr__(self, name):
            return getattr(state, name)

        def close(self):
            pass

    monkeypatch.setattr(cli_reconcile, "_state", lambda: (None, Kept()))

    wide = {"COLUMNS": "200"}  # the table on one line per month
    out = CliRunner().invoke(cli_reconcile.app, ["months", "--portfolio", PF], env=wide)
    assert out.exit_code == 0, out.output
    assert "1 item differs" in out.output and "not-mine" in out.output, out.output
    [key] = [d.key for m in month_marks(state, PF) for d in m.differences]
    answer = ["not-mine", "2026-09", key, "--portfolio", PF]
    out = CliRunner().invoke(cli_reconcile.app, answer, env=wide)
    assert out.exit_code == 0, out.output
    out = CliRunner().invoke(cli_reconcile.app, ["months", "--portfolio", PF], env=wide)
    assert "2026-09" in out.output and "Checked against the broker" in out.output, out.output
    assert "1 deposit or withdrawal on the statement" in out.output, out.output

    out = CliRunner().invoke(cli_reconcile.app, ["months", "--portfolio", PF, "--json"])
    assert out.exit_code == 0, out.output
    assert '"status": "checked"' in out.output


def test_the_owner_answers_for_a_deposit_that_is_not_the_portfolios(state, gw):
    broker, exec_id = bought(state, gw)
    own = StatementCash(kind="deposit", amount=250.0, date=date(2026, 9, 9), currency="USD")

    def check(day):
        eod(state, broker, day, settings=SETTINGS,
            statements=lambda: [september(ours(exec_id), cash=[own])])  # fmt: skip
        return next(m for m in month_marks(state, PF) if m.month == "2026-09")

    [item] = check(OCT_EOD).differences
    with pytest.raises(ValueError, match="no such deposit"):
        answer_flow(state, PF, "2026-09", "statement:x", actor="user:a")
    assert answer_flow(state, PF, "2026-09", item.key, actor="user:a").status == "checked"
    assert month_marks(state, PF)[0].status == "checked"
    # the next checks keep the answer, and it is never taken back
    assert check(OCT_EOD + timedelta(days=1)).status == "checked"
    for sql in ("UPDATE broker_flow_answers SET actor = 'x'", "DELETE FROM broker_flow_answers"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            state.execute(sql)
