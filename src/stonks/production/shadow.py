"""Model books (roadmap 2.4, BL-12): evaluate strategies without trading.

Each ``shadow`` strategy (and, with ``TickSettings.model_books = "all"``,
each ``active`` one too) runs as if it were the sole active strategy, against
its own virtual portfolio persisted in ``shadow_portfolio_snapshots`` (one
row per strategy per ``as_of``), seeded from ``initial_cash``. Its proposed
orders pass through the same risk policy, are "filled" on an in-memory
``SimulatedBroker`` (always simulated, whatever broker the real tick uses),
and are logged to ``shadow_decisions`` as promotion evidence.

Fills follow the paper books (P21, ``production.paper_fills``). With
``paper_fills = "next_open"`` (and a lake) a day's decisions are written as
``working`` and fill at the next session's open: the next evaluation fills
them through the backtest's fill and cost models before the book decides
again, and marks each row ``filled`` (with ``filled_on``) or ``expired``.
With ``close`` they fill at once at the latest close, as before.

Isolation guarantees:

- nothing here reads or writes ``orders`` / ``fills`` / ``portfolio_snapshots``;
- each strategy's decisions + snapshot commit in one transaction, and any
  exception is caught per strategy and reported as a ``failed`` outcome;
- a strategy already evaluated for ``as_of`` (or for a later date) is skipped,
  so re-running a tick never double-applies virtual fills.

The strategy that decides is the instance the tick's signal phase scored
with (``strategies``), so per-day state from ``estimate_return`` reaches
``decide``; without it, each strategy is loaded from the registry.

Like the real tick, a strategy with no ranked picks but open virtual
positions still decides (with no picks) so its exits happen; one with no
picks and a flat portfolio holds, and is only marked to market. A strategy
that could not be scored (``unscored``) is neither: its book is ``failed`` for
the day and nothing is written, and a held name whose own score failed is not
sold (:mod:`stonks.portfolio.unscored`). Buys need
a fresh close (``buyable``); holdings are marked and sold at their last
known close.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Literal

from stonks.core.corporate_actions import CorporateActions
from stonks.core.entries import EntryFill
from stonks.core.protocols import Strategy
from stonks.core.sizes import decide_for_book
from stonks.core.types import Fill, Order, Portfolio
from stonks.execution.orders import make_client_id
from stonks.fx.units import price_scales
from stonks.logging import get_logger
from stonks.portfolio.unscored import hold_decided, unscored_holdings
from stonks.production.corporate_actions import (
    CorporateActionPlan,
    PlannedAction,
    PlanRun,
    Snapshot,
    event_as_dict,
    events_due,
    handled_events,
    ledger_enabled,
    ledger_start,
    model_ledger_id,
    plan_events,
    record_plan,
    start_ledger,
)
from stonks.production.entries import as_entry_fill, book_entries
from stonks.production.prices import drop_stale_opens, held_tickers
from stonks.production.risk import RiskContext, apply_risk, model_book_risk_context
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.soft_fail import ScoreFailure

if TYPE_CHECKING:
    from stonks.production.paper_fills import OpenFill, WorkingOrder
    from stonks.production.tick import TickSettings
    from stonks.store.lake import DuckDBLake

ShadowStatus = Literal["evaluated", "already_evaluated", "out_of_order", "failed"]

_log = get_logger("stonks.production.shadow")


@dataclass(frozen=True)
class ShadowOutcome:
    strategy_id: str
    status: ShadowStatus
    decisions: int = 0
    fills: int = 0
    total_value: float | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "status": self.status,
            "decisions": self.decisions,
            "fills": self.fills,
            "total_value": self.total_value,
            "error": self.error,
        }


def evaluate_shadow_strategies(
    state: SqliteState,
    registry: StrategyRegistry,
    ranked: Sequence[tuple[float, str, str]],
    prices: Mapping[str, float],
    asset_classes: Mapping[str, str],
    as_of: date,
    tick_id: str,
    settings: TickSettings,
    buyable: Collection[str] | None = None,
    volumes: Mapping[str, float] | None = None,
    corporate_actions: CorporateActions | None = None,
    strategies: Callable[[str], Strategy] | None = None,
    statuses: Sequence[str] = ("shadow",),
    risk_context: RiskContext | None = None,
    lake: DuckDBLake | None = None,
    unscored: Mapping[str, ScoreFailure] | None = None,
) -> list[ShadowOutcome]:
    """``buyable`` restricts buys to tickers with a fresh close (default:
    any ticker in ``prices``). ``volumes`` (of each priced bar) feed the
    cost model's impact term, as in the real tick. ``corporate_actions``
    not yet handled for a virtual portfolio are applied to it before it
    decides, exactly as for the real portfolio (and recorded with its
    new snapshot, so once). ``strategies(sid)`` returns the instance that
    decides (default: loaded from the registry); ``statuses`` are the
    registry statuses that keep a model book. ``risk_context`` (history and
    sectors, from ``build_risk_context``) lets the rules that need history
    run; each model book gets its own equity curve and entry dates.
    ``unscored`` is what each strategy could not score today."""
    books = [shadow_book(h.id) for status in statuses for h in registry.list_all(status=status)]
    return evaluate_books(
        state,
        books,
        ranked,
        prices,
        asset_classes,
        as_of,
        tick_id,
        settings,
        buyable=buyable,
        volumes=volumes,
        corporate_actions=corporate_actions,
        strategies=strategies or registry.load,
        risk_context=risk_context,
        lake=lake,
        unscored=unscored,
    )


def evaluate_books(
    state: SqliteState,
    books: Sequence[BookStore],
    ranked: Sequence[tuple[float, str, str]],
    prices: Mapping[str, float],
    asset_classes: Mapping[str, str],
    as_of: date,
    tick_id: str,
    settings: TickSettings,
    *,
    strategies: Callable[[str], Strategy],
    buyable: Collection[str] | None = None,
    volumes: Mapping[str, float] | None = None,
    corporate_actions: CorporateActions | None = None,
    risk_context: RiskContext | None = None,
    lake: DuckDBLake | None = None,
    unscored: Mapping[str, ScoreFailure] | None = None,
) -> list[ShadowOutcome]:
    """Advance each model book in ``books`` (see the module doc).
    ``ranked``, ``strategies`` and ``unscored`` are keyed by book id, and an outcome's
    ``strategy_id`` is the book id too."""
    fresh = set(prices) if buyable is None else set(buyable)
    picks_by_book: dict[str, list[tuple[float, str]]] = {}
    for r, bid, ticker in ranked:
        picks_by_book.setdefault(bid, []).append((r, ticker))

    outcomes: list[ShadowOutcome] = []
    for book in books:
        log = _log.bind(tick_id=tick_id, strategy_id=book.book_id, as_of=as_of.isoformat())
        try:
            outcome = _evaluate_one(
                state,
                book,
                picks_by_book.get(book.book_id, []),
                prices,
                asset_classes,
                as_of,
                tick_id,
                settings,
                fresh,
                volumes or {},
                corporate_actions or CorporateActions(),
                strategies,
                risk_context,
                lake,
                (unscored or {}).get(book.book_id),
            )
        except Exception as exc:
            log.warning("shadow.failed", error=str(exc), error_type=type(exc).__name__)
            outcome = ShadowOutcome(
                strategy_id=book.book_id, status="failed", error=f"{type(exc).__name__}: {exc}"
            )
        else:
            log.info("shadow.outcome", **outcome.as_dict())
        outcomes.append(outcome)
    return outcomes


def _evaluate_one(
    state: SqliteState,
    book: BookStore,
    picks: list[tuple[float, str]],
    prices: Mapping[str, float],
    asset_classes: Mapping[str, str],
    as_of: date,
    tick_id: str,
    settings: TickSettings,
    fresh: Collection[str],
    volumes: Mapping[str, float],
    corporate_actions: CorporateActions,
    strategies: Callable[[str], Strategy],
    risk_context: RiskContext | None = None,
    lake: DuckDBLake | None = None,
    failure: ScoreFailure | None = None,
) -> ShadowOutcome:
    strategy_id = book.book_id
    latest = book.latest_from(state, as_of)
    if latest is not None:
        status: ShadowStatus = (
            "already_evaluated" if latest == as_of.isoformat() else "out_of_order"
        )
        return ShadowOutcome(strategy_id=strategy_id, status=status)
    if failure is not None and failure.whole:
        return ShadowOutcome(strategy_id=strategy_id, status="failed", error=failure.error)

    portfolio, since = book.load(state, settings.initial_cash)
    working = book.working(state)
    # the events of its own tickers, by the rules of a real book's ledger
    ledger = model_ledger_id(book.book_id)
    begun: date | None = None
    plan = CorporateActionPlan()
    if lake is not None and ledger_enabled(state):
        begun = ledger_start(state, ledger) or since or as_of
        own = {*held_tickers(portfolio.positions), *(w.order.ticker for w in working)}
        plan = plan_events(
            lake,
            CorporateActions({t: corporate_actions.for_ticker(t) for t in own}),
            as_of=as_of,
            start=begun,
            handled=handled_events(state, ledger),
            history=lambda: book.history(state),
        )
        for event in plan.deferred:
            _log.warning(
                "shadow.corporate_action_deferred", strategy_id=strategy_id, **event_as_dict(event)
            )
    else:
        plan.due = [
            PlannedAction(e, None) for e in events_due(corporate_actions, since=since, as_of=as_of)
        ]
    events = PlanRun(portfolio, plan, withholding_rate=settings.dividend_withholding_rate)
    # P21: yesterday's working decisions fill at today's open first, as a
    # backtest fills its queue before the next decision.
    next_open = lake is not None and settings.paper_fills == "next_open"
    settled: list[OpenFill] = []
    if lake is not None and next_open:
        from stonks.production.paper_fills import sweep_orders

        settled = sweep_orders(
            lake,
            portfolio,
            working,
            as_of=as_of,
            make_broker=lambda held: settings.simulated_costs.build_broker(
                held, fill_model=settings.execution.fill_model()
            ),
            actions=corporate_actions,
            before_day=events.through,
        )
    events.finish()
    # Load even without picks: the Ranker silently skips a strategy that
    # fails to load, and that must surface as ``failed``, not ``evaluated``.
    strategy = strategies(strategy_id)

    orders: list[Order] = []
    portfolio.last_decided = since
    if lake is not None:
        # a stop counts from the price this book paid, as in the real tick
        portfolio.entries = book_entries(
            lake,
            [*book.entry_fills(state), *(as_entry_fill(o.fill) for o in settled if o.fill)],
            portfolio.positions,
            as_of,
        )
        portfolio.price_units = price_scales(lake, list(prices))
    if picks or held_tickers(portfolio.positions):
        # a model book follows one strategy and never shorts
        decided = decide_for_book(strategy, picks, portfolio, prices, as_of, alone=True)
        if failure is not None:
            keep = unscored_holdings(
                portfolio, {strategy_id: failure}, {}, [strategy_id], decided=decided
            )
            decided = hold_decided(decided, portfolio, prices, keep)
        proposed, _ = drop_stale_opens(decided, fresh, portfolio.positions)
        risk_result = apply_risk(
            proposed,
            portfolio,
            prices,
            asset_classes,
            settings.risk,
            slippage_bps=settings.slippage_bps,
            fee_per_trade=settings.fee_per_trade,
            cost_model=settings.costs,
            volumes=volumes,
            context=(
                model_book_risk_context(
                    risk_context, state, strategy_id, portfolio, as_of, book=book
                )
                if risk_context is not None
                else None
            ),
        )
        # 23.1: model books size to lots as a backtest does (P21)
        sized = settings.lot_rule(external=False).size(
            risk_result.orders, portfolio.positions, prices, asset_classes
        )
        orders = [
            replace(
                o,
                tick_id=tick_id,
                strategy_id=strategy_id,
                client_id=make_client_id(
                    as_of=as_of, strategy_id=strategy_id, ticker=o.ticker, side=o.side
                ),
            )
            for o in _one_per_side(sized.orders)
        ]

    results: list[tuple[Order, Fill | None]]
    if next_open:
        results = [(o, None) for o in orders]  # working until the next open
    else:
        # Always an in-memory simulated broker: shadow must never reach a
        # real one. Same costs, asset classes and volumes as the real tick.
        broker = settings.simulated_costs.build_broker(portfolio)
        broker.set_asset_classes(asset_classes)  # type: ignore[arg-type]
        broker.set_prices(prices, as_of=as_of, volumes=volumes)
        results = [(o, broker.place_order(o)) for o in orders]

    total_value = portfolio.total_value(prices)
    now = _iso_now()

    def record_events() -> None:
        if begun is not None:
            start_ledger(state, ledger, begun)
            record_plan(
                state,
                plan,
                events.records,
                portfolio_id=ledger,
                tick_id=tick_id,
                as_of=as_of,
                now=now,
            )

    book.write(
        state,
        tick_id,
        as_of,
        results,
        portfolio,
        total_value,
        prices,
        now,
        working=next_open,
        settled=settled,
        alongside=record_events,
    )

    fills = sum(1 for o in settled if o.fill is not None)
    fills += sum(1 for _, f in results if f is not None)
    return ShadowOutcome(
        strategy_id=strategy_id,
        status="evaluated",
        decisions=len(results),
        fills=fills,
        total_value=total_value,
    )


def _one_per_side(orders: Sequence[Order]) -> list[Order]:
    """One order per (ticker, side), quantities summed: a model book keys
    its decisions by strategy, day, ticker and side, so a rule's top-up
    (e.g. a max_holding forced sell next to the strategy's own partial
    sell) must join the strategy's order, not collide with it."""
    merged: dict[tuple[str, str], Order] = {}
    for o in orders:
        key = (o.ticker, o.side)
        prev = merged.get(key)
        merged[key] = o if prev is None else replace(prev, quantity=prev.quantity + o.quantity)
    return list(merged.values())


@dataclass(frozen=True)
class BookStore:
    """Where one model book lives: a decisions table, a snapshots table and
    the key columns that pick the book's rows. :func:`shadow_book` is a
    registered strategy's book. ``production.version_books`` keeps one per
    model version."""

    book_id: str
    decisions: str
    snapshots: str
    key: tuple[tuple[str, Any], ...]

    @property
    def _where(self) -> str:
        return " AND ".join(f"{col} = ?" for col, _ in self.key)

    @property
    def _args(self) -> list[Any]:
        return [value for _, value in self.key]

    def latest_from(self, state: SqliteState, as_of: date) -> str | None:
        """The latest snapshot date on or after ``as_of``, if any."""
        rows = state.sql(
            f"SELECT as_of FROM {self.snapshots} WHERE {self._where} AND as_of >= ?"
            " ORDER BY as_of DESC LIMIT 1",
            [*self._args, as_of.isoformat()],
        )
        return rows[0]["as_of"] if rows else None

    def load(self, state: SqliteState, initial_cash: float) -> tuple[Portfolio, date | None]:
        """The latest virtual portfolio and its snapshot's ``as_of`` (``None``
        when freshly seeded)."""
        rows = state.sql(
            f"SELECT as_of, cash, positions_json FROM {self.snapshots} WHERE {self._where}"
            " ORDER BY as_of DESC, id DESC LIMIT 1",
            self._args,
        )
        if not rows:
            return Portfolio(cash=initial_cash, positions={}), None
        row = rows[0]
        portfolio = Portfolio(cash=float(row["cash"]), positions=json.loads(row["positions_json"]))
        return portfolio, date.fromisoformat(row["as_of"]) if row["as_of"] else None

    def history(self, state: SqliteState) -> list[Snapshot]:
        """The book's positions of each snapshot day, oldest first."""
        rows = state.sql(
            f"SELECT as_of, positions_json FROM {self.snapshots} WHERE {self._where}"
            " AND as_of IS NOT NULL ORDER BY as_of, id",
            self._args,
        )
        by_day = {date.fromisoformat(r["as_of"]): json.loads(r["positions_json"]) for r in rows}
        return sorted(by_day.items())

    def filled(
        self, state: SqliteState, tickers: Sequence[str], as_of: date
    ) -> list[tuple[str, str, float, date]]:
        """``(ticker, side, quantity, as_of)`` of the book's filled
        decisions in ``tickers`` up to ``as_of``, oldest first."""
        if not tickers:
            return []
        marks = ",".join("?" for _ in tickers)
        day = "COALESCE(filled_on, as_of)" if self._has_filled_on(state) else "as_of"
        rows = state.sql(
            f"SELECT ticker, side, quantity, {day} AS as_of FROM {self.decisions}"
            f" WHERE {self._where} AND status = 'filled' AND ticker IN ({marks})"
            f" AND {day} <= ? ORDER BY {day}, id",
            [*self._args, *tickers, as_of.isoformat()],
        )
        return [
            (r["ticker"], r["side"], float(r["quantity"]), date.fromisoformat(r["as_of"]))
            for r in rows
        ]

    def entry_fills(self, state: SqliteState) -> list[EntryFill]:
        """The book's filled decisions with the price each paid, oldest
        first (``core.entries``)."""
        day = "COALESCE(filled_on, as_of)" if self._has_filled_on(state) else "as_of"
        rows = state.sql(
            f"SELECT ticker, side, quantity, price, {day} AS day FROM {self.decisions}"
            f" WHERE {self._where} AND status = 'filled' AND price IS NOT NULL"
            f" ORDER BY {day}, id",
            self._args,
        )
        return [
            EntryFill(
                ticker=r["ticker"],
                quantity=float(r["quantity"]) * (1.0 if r["side"] == "buy" else -1.0),
                price=float(r["price"]),
                at=datetime.fromisoformat(r["day"]),
            )
            for r in rows
        ]

    def working(self, state: SqliteState) -> list[WorkingOrder]:
        """The book's decisions still waiting for their next open, oldest
        first (none before migration 047)."""
        from stonks.production.paper_fills import WorkingOrder

        if not self._has_filled_on(state):
            return []
        rows = state.sql(
            f"SELECT as_of, ticker, side, quantity FROM {self.decisions}"
            f" WHERE {self._where} AND status = 'working' ORDER BY as_of, id",
            self._args,
        )
        return [
            WorkingOrder(
                order=Order(
                    client_id=_decision_key(r["as_of"], r["ticker"], r["side"]),
                    ticker=r["ticker"],
                    side=r["side"],
                    quantity=float(r["quantity"]),
                    strategy_id=self.book_id,
                ),
                decided_on=date.fromisoformat(r["as_of"]),
            )
            for r in rows
        ]

    def _has_filled_on(self, state: SqliteState) -> bool:
        """The decisions table has ``filled_on`` (migration 047)."""
        rows = state.sql(f"SELECT name FROM pragma_table_info('{self.decisions}')")
        return any(r["name"] == "filled_on" for r in rows)

    def _settle(self, state: SqliteState, outcome: OpenFill) -> None:
        """Mark one working decision filled at its open, or expired."""
        day, ticker, side = outcome.order.client_id.split("|")
        fill = outcome.fill
        on = outcome.bar_day.isoformat() if fill is not None and outcome.bar_day else None
        state.execute(
            f"UPDATE {self.decisions} SET status = ?, quantity = ?, price = ?, filled_on = ?"
            f" WHERE {self._where} AND as_of = ? AND ticker = ? AND side = ?"
            " AND status = 'working'",
            [
                "filled" if fill else "expired",
                fill.quantity if fill else outcome.order.quantity,
                fill.price if fill else None,
                on,
                *self._args,
                day,
                ticker,
                side,
            ],
        )

    def curve(self, state: SqliteState) -> list[tuple[date, float]]:
        """``(as_of, total_value)`` of every snapshot, oldest first."""
        rows = state.sql(
            f"SELECT as_of, total_value FROM {self.snapshots} WHERE {self._where} ORDER BY as_of",
            self._args,
        )
        return [(date.fromisoformat(r["as_of"]), float(r["total_value"])) for r in rows]

    def write(
        self,
        state: SqliteState,
        tick_id: str,
        as_of: date,
        results: Sequence[tuple[Order, Fill | None]],
        portfolio: Portfolio,
        total_value: float,
        prices: Mapping[str, float],
        now: str,
        *,
        working: bool = False,
        settled: Sequence[OpenFill] = (),
        alongside: Callable[[], None] | None = None,
    ) -> None:
        """The day's decisions and snapshot, in one transaction. With
        ``working`` the decisions wait for the next open. ``settled`` are
        earlier working decisions this run filled or let lapse.
        ``alongside`` writes what must land with the snapshot or not at
        all."""
        cols = [col for col, _ in self.key]
        key_cols = ", ".join(cols)
        key_marks = ", ".join("?" for _ in cols)
        filled_on = self._has_filled_on(state)
        with state.transaction():
            if alongside is not None:
                alongside()
            for outcome in settled:
                self._settle(state, outcome)
            for order, fill in results:
                state.execute(
                    f"""
                    INSERT INTO {self.decisions}
                        (tick_id, {key_cols}, as_of, ticker, side, quantity, price, status,
                         created_at)
                    VALUES (?, {key_marks}, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT ({key_cols}, as_of, ticker, side) DO NOTHING
                    """,
                    [
                        tick_id,
                        *self._args,
                        as_of.isoformat(),
                        order.ticker,
                        order.side,
                        fill.quantity if fill else order.quantity,
                        fill.price if fill else prices.get(order.ticker),
                        "working" if working else ("filled" if fill else "rejected"),
                        now,
                    ],
                )
                if fill is not None and filled_on:
                    state.execute(
                        f"UPDATE {self.decisions} SET filled_on = ? WHERE {self._where}"
                        " AND as_of = ? AND ticker = ? AND side = ?",
                        [
                            as_of.isoformat(),
                            *self._args,
                            as_of.isoformat(),
                            order.ticker,
                            order.side,
                        ],
                    )
            state.execute(
                f"""
                INSERT INTO {self.snapshots}
                    (tick_id, {key_cols}, as_of, taken_at, cash, positions_json, total_value)
                VALUES (?, {key_marks}, ?, ?, ?, ?, ?)
                """,
                [
                    tick_id,
                    *self._args,
                    as_of.isoformat(),
                    now,
                    portfolio.cash,
                    json.dumps(portfolio.positions, sort_keys=True),
                    total_value,
                ],
            )


def _decision_key(as_of: str, ticker: str, side: str) -> str:
    """A working decision's key: its day, ticker and side."""
    return f"{as_of}|{ticker}|{side}"


def shadow_book(strategy_id: str) -> BookStore:
    """A registered strategy's model book."""
    return BookStore(
        book_id=strategy_id,
        decisions="shadow_decisions",
        snapshots="shadow_portfolio_snapshots",
        key=(("strategy_id", strategy_id),),
    )


def shadow_held_tickers(state: SqliteState) -> list[str]:
    """Every ticker held in any strategy's latest virtual portfolio."""
    return held_in_latest(state, "shadow_portfolio_snapshots", ("strategy_id",))


def held_in_latest(state: SqliteState, table: str, key: Sequence[str]) -> list[str]:
    """Every ticker held in the latest snapshot of each book in ``table``."""
    cols = ", ".join(key)
    latest: dict[tuple[Any, ...], str] = {}
    for row in state.sql(f"SELECT {cols}, positions_json FROM {table} ORDER BY as_of, id"):
        latest[tuple(row[c] for c in key)] = row["positions_json"]
    held: set[str] = set()
    for positions_json in latest.values():
        held.update(held_tickers(json.loads(positions_json)))
    return sorted(held)


def _iso_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
