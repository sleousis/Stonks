"""The options strategies that run each day, and what each day did
(REQ-LEAD-OPT-1, migration 168).

An :class:`OptionStrategyRun` is one options strategy with its settings
and underlyings on one portfolio: a simulated one (paper) or a broker one
(real money). A portfolio runs one at a time. Its days, the orders it asked
for and the validated backtests are append-only, so the evidence a real
run needs (``evidence.py``) can always be read back.

The :func:`fingerprint` names the strategy with every setting (defaults
filled in) and its underlyings. A paper run, a backtest and a real run
count as the same thing only when it matches.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from stonks.accounts.audit import AuditLog
from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.options.strategy import OptionStrategy
from stonks.store.state import SqliteState

RunStatus = Literal["running", "stopped"]
#: ``ok``: every underlying had real stored quotes. Only these days count.
DayStatus = Literal["ok", "no_quotes", "synthetic", "error"]

RUNS = "option_strategy_runs"
#: The key of an order's ``decision_context`` that names its run.
RUN_KEY = "option_run"


class StrategyRunError(ValueError):
    """A start or stop that breaks a rule. The text is for the trader."""


def runs_enabled(state: SqliteState) -> bool:
    """The state DB carries the tables (migration 168)."""
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [RUNS])
    return bool(rows)


def is_paper_book(state: SqliteState, portfolio_id: str) -> bool:
    """A simulated portfolio nothing real can trade in. The default one is
    not: an install may point it at a broker, and the daily trading run
    keeps its book."""
    rows = state.sql("SELECT kind, live_stage FROM portfolios WHERE id = ?", [portfolio_id])
    return (
        bool(rows)
        and portfolio_id != DEFAULT_PORTFOLIO_ID
        and rows[0]["kind"] == "simulated"
        and rows[0]["live_stage"] in (None, "sim_paper")
    )


def option_strategy(name: str, params: Mapping[str, Any] | None = None) -> OptionStrategy:
    """The registered options strategy ``name`` with ``params``."""
    from stonks.options.strategies import option_strategy_catalog

    catalog = option_strategy_catalog()
    cls = catalog.get(name)
    if cls is None:
        raise StrategyRunError(
            f"unknown options strategy {name!r}: choose one of {', '.join(sorted(catalog))}"
        )
    try:
        return cls(dict(params or {}) or None)
    except (TypeError, ValueError) as exc:
        raise StrategyRunError(f"bad settings for {name}: {exc}") from None


def clean_underlyings(underlyings: Sequence[str]) -> tuple[str, ...]:
    """Upper case, each once, sorted. Only US listings have live options
    (REQ-ADV-OPTLIVE-14)."""
    from stonks.options.snapshot import OPTION_MARKETS

    out = sorted({u.strip().upper() for u in underlyings if u.strip()})
    if not out:
        raise StrategyRunError("name at least one underlying, for example AAPL.US")
    other = [u for u in out if not u.endswith(OPTION_MARKETS)]
    if other:
        raise StrategyRunError(f"options trade on US listings only, not on {', '.join(other)}")
    return tuple(out)


def fingerprint(strategy: str, params: Mapping[str, Any] | None, underlyings: Sequence[str]) -> str:
    """The identity of a strategy with its settings and underlyings."""
    full = option_strategy(strategy, params).params
    raw = json.dumps(
        [strategy, full, sorted({u.strip().upper() for u in underlyings})],
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


@dataclass(frozen=True)
class OptionStrategyRun:
    id: str
    portfolio_id: str
    strategy: str
    params: Mapping[str, Any]
    underlyings: tuple[str, ...]
    fingerprint: str
    status: RunStatus
    started_at: str
    started_by: str
    reason: str | None = None
    stopped_at: str | None = None
    stopped_by: str | None = None
    stop_reason: str | None = None

    @property
    def running(self) -> bool:
        return self.status == "running"

    def build(self) -> OptionStrategy:
        return option_strategy(self.strategy, self.params)

    @classmethod
    def from_row(cls, row: Any) -> OptionStrategyRun:
        return cls(
            id=row["id"],
            portfolio_id=row["portfolio_id"],
            strategy=row["strategy"],
            params=json.loads(row["params_json"]),
            underlyings=tuple(json.loads(row["underlyings_json"])),
            fingerprint=row["fingerprint"],
            status=row["status"],
            started_at=row["started_at"],
            started_by=row["started_by"],
            reason=row["reason"],
            stopped_at=row["stopped_at"],
            stopped_by=row["stopped_by"],
            stop_reason=row["stop_reason"],
        )


@dataclass(frozen=True)
class RunDay:
    as_of: date
    status: DayStatus
    orders: int = 0
    filled: int = 0
    equity: float | None = None
    detail: Mapping[str, Any] = field(default_factory=dict[str, Any])


# ---- runs -----------------------------------------------------------------------------


def list_runs(
    state: SqliteState,
    portfolio_ids: Sequence[str] | None = None,
    *,
    running_only: bool = False,
) -> list[OptionStrategyRun]:
    """Newest first. ``portfolio_ids``: only runs of those portfolios."""
    if not runs_enabled(state) or (portfolio_ids is not None and not portfolio_ids):
        return []
    where: list[str] = []
    params: list[Any] = []
    if portfolio_ids is not None:
        where.append(f"portfolio_id IN ({', '.join('?' for _ in portfolio_ids)})")
        params += list(portfolio_ids)
    if running_only:
        where.append("status = 'running'")
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    rows = state.sql(f"SELECT * FROM {RUNS}{clause} ORDER BY started_at DESC, rowid DESC", params)
    return [OptionStrategyRun.from_row(r) for r in rows]


def running_in(state: SqliteState, portfolio_id: str) -> OptionStrategyRun | None:
    found = list_runs(state, [portfolio_id], running_only=True)
    return found[0] if found else None


def get_run(state: SqliteState, run_id: str) -> OptionStrategyRun | None:
    if not runs_enabled(state):
        return None
    rows = state.sql(f"SELECT * FROM {RUNS} WHERE id = ?", [run_id])
    return OptionStrategyRun.from_row(rows[0]) if rows else None


def start_run(
    state: SqliteState,
    portfolio_id: str,
    strategy: str,
    params: Mapping[str, Any] | None,
    underlyings: Sequence[str],
    *,
    actor: str,
    reason: str | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> OptionStrategyRun:
    """Start ``strategy`` on ``portfolio_id``. Who may start it, and on
    which portfolio, is checked by the service layer before this runs."""
    names = clean_underlyings(underlyings)
    built = option_strategy(strategy, params)
    run_id = f"osr_{secrets.token_hex(8)}"
    with state.transaction():
        current = running_in(state, portfolio_id)
        if current is not None:
            raise StrategyRunError(
                f"{current.strategy} already runs on this portfolio: stop it first"
            )
        state.execute(
            f"INSERT INTO {RUNS} (id, portfolio_id, strategy, params_json, underlyings_json,"
            " fingerprint, reason, started_at, started_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                run_id,
                portfolio_id,
                strategy,
                json.dumps(built.params, sort_keys=True, default=str),
                json.dumps(list(names)),
                fingerprint(strategy, params, names),
                (reason or "").strip() or None,
                iso_now(clock),
                actor,
            ],
        )
        AuditLog(state).record(
            actor,
            "options.strategy_started",
            "portfolio",
            portfolio_id,
            portfolio_id=portfolio_id,
            details={"run": run_id, "strategy": strategy, "underlyings": list(names)},
        )
    run = get_run(state, run_id)
    assert run is not None
    return run


def stop_run(
    state: SqliteState,
    run_id: str,
    *,
    actor: str,
    reason: str,
    clock: Clock = SYSTEM_CLOCK,
) -> OptionStrategyRun:
    """Stop a run. Its open positions stay: expiry closes still handle
    them, and nothing new opens. Stopping twice changes nothing."""
    run = get_run(state, run_id)
    if run is None:
        raise StrategyRunError(f"no options strategy run {run_id}")
    if not run.running:
        return run
    if not reason.strip():
        raise StrategyRunError("say why the strategy stops")
    with state.transaction():
        state.execute(
            f"UPDATE {RUNS} SET status = 'stopped', stopped_at = ?, stopped_by = ?,"
            " stop_reason = ? WHERE id = ? AND status = 'running'",
            [iso_now(clock), actor, reason.strip(), run_id],
        )
        AuditLog(state).record(
            actor,
            "options.strategy_stopped",
            "portfolio",
            run.portfolio_id,
            portfolio_id=run.portfolio_id,
            details={"run": run_id, "strategy": run.strategy, "reason": reason.strip()},
        )
    stopped = get_run(state, run_id)
    assert stopped is not None
    return stopped


# ---- days and orders ------------------------------------------------------------------


def record_day(
    state: SqliteState, run_id: str, day: RunDay, *, clock: Clock = SYSTEM_CLOCK
) -> None:
    """One row per run and day. The first one stands."""
    state.execute(
        "INSERT INTO option_strategy_days (run_id, as_of, status, orders, filled, equity,"
        " detail_json, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (run_id, as_of) DO NOTHING",
        [
            run_id,
            day.as_of.isoformat(),
            day.status,
            day.orders,
            day.filled,
            day.equity,
            json.dumps(dict(day.detail), sort_keys=True, default=str),
            iso_now(clock),
        ],
    )


def run_days(state: SqliteState, run_id: str) -> list[RunDay]:
    """Oldest first."""
    rows = state.sql("SELECT * FROM option_strategy_days WHERE run_id = ? ORDER BY as_of", [run_id])
    return [
        RunDay(
            as_of=date.fromisoformat(r["as_of"]),
            status=r["status"],
            orders=int(r["orders"]),
            filled=int(r["filled"]),
            equity=r["equity"],
            detail=json.loads(r["detail_json"]),
        )
        for r in rows
    ]


@dataclass(frozen=True)
class RunCombo:
    """One order a run asked for (its legs are ``<combo_id>:<n>``)."""

    run_id: str
    combo_id: str
    group_id: str
    structure: str
    underlying: str
    effect: Literal["open", "close"]
    decided_on: date
    first_expiry: date | None = None
    max_loss: float | None = None
    max_loss_currency: str | None = None
    max_loss_eur: float | None = None
    covered_by: Literal["cash", "shares"] | None = None


def record_combo(
    state: SqliteState, portfolio_id: str, combo: RunCombo, *, clock: Clock = SYSTEM_CLOCK
) -> None:
    state.execute(
        "INSERT INTO option_strategy_combos (run_id, portfolio_id, combo_id, group_id, structure,"
        " underlying, effect, decided_on, first_expiry, max_loss, max_loss_currency,"
        " max_loss_eur, covered_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (portfolio_id, combo_id) DO NOTHING",
        [
            combo.run_id,
            portfolio_id,
            combo.combo_id,
            combo.group_id,
            combo.structure,
            combo.underlying,
            combo.effect,
            combo.decided_on.isoformat(),
            combo.first_expiry.isoformat() if combo.first_expiry else None,
            combo.max_loss,
            combo.max_loss_currency,
            combo.max_loss_eur,
            combo.covered_by,
            iso_now(clock),
        ],
    )


def _combo(row: Any) -> RunCombo:
    return RunCombo(
        run_id=row["run_id"],
        combo_id=row["combo_id"],
        group_id=row["group_id"],
        structure=row["structure"],
        underlying=row["underlying"],
        effect=row["effect"],
        decided_on=date.fromisoformat(row["decided_on"]),
        first_expiry=date.fromisoformat(row["first_expiry"]) if row["first_expiry"] else None,
        max_loss=row["max_loss"],
        max_loss_currency=row["max_loss_currency"],
        max_loss_eur=row["max_loss_eur"],
        covered_by=row["covered_by"],
    )


def portfolio_combos(state: SqliteState, portfolio_id: str) -> dict[str, RunCombo]:
    """Every order the runs of ``portfolio_id`` asked for, by combo id."""
    if not runs_enabled(state):
        return {}
    rows = state.sql(
        "SELECT * FROM option_strategy_combos WHERE portfolio_id = ? ORDER BY id", [portfolio_id]
    )
    return {r["combo_id"]: _combo(r) for r in rows}
