"""What an options strategy would have shown after a month on paper."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from stonks.options.live import strategy_runs as runs
from stonks.options.live.evidence import MIN_PAPER_DAYS, record_backtest
from stonks.store.state import SqliteState

FIRST = date(2026, 1, 5)


def write_evidence(
    state: SqliteState,
    run_id: str,
    portfolio_id: str,
    owner_id: str,
    strategy: str,
    params: dict[str, Any],
    underlyings: list[str],
    *,
    leave_out: str = "",
) -> None:
    """Every step for the paper run ``run_id``. ``leave_out`` names one step
    that is missing (``backtest``, ``paper_days`` or ``expiry``)."""
    if leave_out != "backtest":
        record_backtest(
            state,
            strategy=strategy,
            params=params,
            underlyings=underlyings,
            start=date(2024, 1, 2),
            end=date(2025, 12, 31),
            verdict="passed",
            sources=["eodhd"],
            real_quote_days=250,
            owner_id=owner_id,
        )
    days = MIN_PAPER_DAYS - (1 if leave_out == "paper_days" else 0)
    for n in range(days):
        runs.record_day(state, run_id, runs.RunDay(FIRST + timedelta(days=n), "ok"))
    if leave_out == "expiry":
        return
    combo, contract = f"cmb-{run_id}", f"{underlyings[0]}:2026-01-16:C:200"
    runs.record_combo(
        state,
        portfolio_id,
        runs.RunCombo(
            run_id=run_id,
            combo_id=combo,
            group_id=combo,
            structure="bull_call_spread",
            underlying=underlyings[0],
            effect="open",
            decided_on=FIRST,
            first_expiry=FIRST + timedelta(days=11),
            max_loss=180.0,
            max_loss_currency="USD",
            max_loss_eur=163.64,
            covered_by="cash",
        ),
    )
    day = FIRST.isoformat()
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, status, order_type, created_at,"
        " updated_at, portfolio_id) VALUES (?, ?, 'buy', 1, 'filled', 'limit', ?, ?, ?)",
        [f"{combo}:0", contract, day, day, portfolio_id],
    )
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES (?, ?, 1, 2.0, 0.65, ?, ?)",
        [f"{combo}:0", contract, day, portfolio_id],
    )
