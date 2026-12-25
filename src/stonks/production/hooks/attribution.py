"""Position attribution (BL-12, W2.1): after each portfolio trades, record
which strategy (and subscription) each held position belongs to, as shares
summing to 1 per ticker, so P&L can be attributed per strategy per
portfolio (``position_attribution``, migration ``013``).

A ticker the pipeline decided on this tick takes its fresh shares (the
target book's split for a constructor, the deciding strategy for
``single_winner`` buys); every other holding keeps the owners the run decided
with. A re-run of the same day replaces that day's rows.

A run writes no row for a buy that has not filled yet: a paper order fills at
the next open, and a broker may fill after the run. :func:`holding_shares`
is the one answer to whose a holding is, and reads that order then.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from datetime import date
from typing import Any

from stonks.production.hooks import PortfolioHookContext, PostTickHook, register_hook
from stonks.production.ledger import ledger_columns, ledger_filter
from stonks.store.state import SqliteState

TABLE = "position_attribution"
_EPS = 1e-12


def attribution_enabled(state: SqliteState) -> bool:
    row = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE])
    return bool(row)


def load_attribution(
    state: SqliteState, portfolio_id: str, as_of: date
) -> dict[str, dict[str, float]]:
    """Per ticker, the shares of its latest attribution on or before
    ``as_of`` in ``portfolio_id`` (empty without the table)."""
    return {t: shares for t, (_, shares) in _last_rows(state, portfolio_id, as_of).items()}


def holding_shares(
    state: SqliteState,
    portfolio_id: str,
    positions: Mapping[str, float],
    as_of: date,
    *,
    just_filled: Collection[str] = (),
) -> dict[str, dict[str, float]]:
    """:func:`load_attribution`, corrected for each of ``positions`` that an
    order decided after its last row opened or raised: that order's
    strategies own it. ``just_filled`` are the client ids this run filled and
    has not recorded yet. A ticker nobody is known to own is left out."""
    rows = _last_rows(state, portfolio_id, as_of)
    out = {t: shares for t, (_, shares) in rows.items()}
    for ticker, (day, shares) in _last_openings(
        state, portfolio_id, positions, as_of, just_filled
    ).items():
        if ticker not in rows or rows[ticker][0] < day:
            out[ticker] = shares
    return out


def _last_openings(
    state: SqliteState,
    portfolio_id: str,
    positions: Mapping[str, float],
    as_of: date,
    just_filled: Collection[str],
) -> dict[str, tuple[str, dict[str, float]]]:
    """Per held ticker, the decision day and the strategies of the last order
    on the position's side (a buy for a long, a sell for a short) that
    traded, whole or in part."""
    held = {t: q for t, q in positions.items() if abs(q) > _EPS}
    if not held:
        return {}
    columns = ledger_columns(state, "orders")
    where, params = ledger_filter(state, "orders", portfolio_id, alias="o")
    # the day of the decision: ``created_at`` is when the row was written
    decided = "o.decided_at" if "decided_at" in columns else "NULL"
    context = "o.decision_context_json" if "decision_context_json" in columns else "NULL"
    tickers = ",".join("?" for _ in held)
    filled = ",".join("?" for _ in just_filled)
    rows = state.sql(
        f"""
        SELECT o.ticker, o.side, o.strategy_id, {context} AS context,
               substr(COALESCE({decided}, o.created_at), 1, 10) AS day
          FROM orders o
         WHERE {where} AND o.strategy_id IS NOT NULL AND o.ticker IN ({tickers})
           AND ({decided} IS NULL OR substr({decided}, 1, 10) <= ?)
           AND (o.status IN ('filled', 'partially_filled') OR o.client_id IN ({filled})
                OR EXISTS (SELECT 1 FROM fills f WHERE f.order_client_id = o.client_id))
         ORDER BY day DESC, o.updated_at DESC, o.created_at DESC, o.rowid DESC
        """,
        [*params, *held, as_of.isoformat(), *just_filled],
    )
    out: dict[str, tuple[str, dict[str, float]]] = {}
    for r in rows:
        if r["ticker"] not in out and (r["side"] == "buy") == (held[r["ticker"]] > 0):
            shares = json.loads(r["context"] or "{}").get("shares")
            out[r["ticker"]] = r["day"], shares or {r["strategy_id"]: 1.0}
    return out


def _last_rows(
    state: SqliteState, portfolio_id: str, as_of: date
) -> dict[str, tuple[str, dict[str, float]]]:
    """Per ticker, the day and the shares of its latest attribution."""
    if not attribution_enabled(state):
        return {}
    rows = state.sql(
        f"""
        SELECT a.ticker, a.strategy_id, a.weight_share, a.as_of
          FROM {TABLE} a
          JOIN (SELECT ticker, MAX(as_of) AS as_of FROM {TABLE}
                 WHERE portfolio_id = ? AND as_of <= ? GROUP BY ticker) m
            ON m.ticker = a.ticker AND m.as_of = a.as_of
         WHERE a.portfolio_id = ?
         ORDER BY a.ticker, a.strategy_id
        """,
        [portfolio_id, as_of.isoformat(), portfolio_id],
    )
    out: dict[str, tuple[str, dict[str, float]]] = {}
    for r in rows:
        shares = out.setdefault(r["ticker"], (r["as_of"], {}))[1]
        shares[r["strategy_id"]] = float(r["weight_share"])
    return out


@register_hook
class PositionAttribution(PostTickHook):
    name = "position_attribution"
    stage = "portfolio"
    order = 10

    def run(self, ctx: PortfolioHookContext) -> Mapping[str, Any] | None:
        state = ctx.state
        if not ctx.scoped or not attribution_enabled(state):
            return None
        pipeline = ctx.pipeline
        fresh = pipeline.attribution if pipeline is not None else {}
        targets = pipeline.target_book.weights if pipeline is not None else {}
        decided = pipeline is not None and pipeline.decided_by is not None
        prior = ctx.owners
        if prior is None:
            prior = load_attribution(state, ctx.portfolio_id, ctx.as_of)
        rows: list[list[Any]] = []
        now = _iso_now()
        for ticker, quantity in sorted(ctx.portfolio.positions.items()):
            if abs(quantity) <= _EPS:
                continue
            if ticker in fresh:
                shares, source = fresh[ticker], "decision" if decided else "target"
                target = None if decided else targets.get(ticker)
            elif ticker in prior:
                shares, source, target = prior[ticker], "carried", None
            else:
                continue
            for strategy_id, share in sorted(shares.items()):
                rows.append(
                    [
                        ctx.tick_id,
                        ctx.portfolio_id,
                        ctx.as_of.isoformat(),
                        ticker,
                        strategy_id,
                        ctx.subscription_ids.get(strategy_id),
                        float(quantity),
                        target,
                        float(share),
                        source,
                        now,
                    ]
                )
        state.execute(
            f"DELETE FROM {TABLE} WHERE portfolio_id = ? AND as_of = ?",
            [ctx.portfolio_id, ctx.as_of.isoformat()],
        )
        for row in rows:
            state.execute(
                f"""
                INSERT INTO {TABLE}
                    (tick_id, portfolio_id, as_of, ticker, strategy_id, subscription_id,
                     quantity, target_weight, weight_share, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )
        return None


def _iso_now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat(timespec="seconds")
