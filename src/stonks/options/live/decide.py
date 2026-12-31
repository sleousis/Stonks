"""One day of an options strategy (REQ-LEAD-OPT-1).

:class:`StrategyDay` holds what a run needs for one session: the stored
chains, prices, dividends and rates up to that day (P12), and whether the
day counts. :meth:`StrategyDay.decide` rebuilds the strategy's book from
the ledger, asks the strategy with the backtest's own code, and gives the
orders a stable id per portfolio, day and order, so a second run of a day
adds nothing.

A real account may hold more than the strategy bought. The strategy then
sees its own option positions, the shares the account holds in its
underlyings (to write covered calls or buy puts on) and the account's
cash. It never buys shares there: that is the trader's own decision, and
the stock risk rules do not run on this path.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import TYPE_CHECKING

from stonks.backtest.options_engine import (
    OptionMarketData,
    OptionsBacktestConfig,
    OptionsBacktester,
)
from stonks.backtest.options_ledger import OptionLedger
from stonks.core.combos import ComboOrder
from stonks.core.types import Portfolio
from stonks.options.live.book import clip_to_account, replay
from stonks.options.live.known_loss import Convert
from stonks.options.live.strategy_runs import RUN_KEY, DayStatus, OptionStrategyRun
from stonks.options.strategy import OptionStrategy
from stonks.store.state import SqliteState

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake

#: The key of an order's ``decision_context`` that names the strategy.
STRATEGY_KEY = "option_strategy"


@dataclass(frozen=True)
class Decision:
    combos: tuple[ComboOrder, ...]
    #: The option positions tied together by structure (the risk rules'
    #: groups).
    groups: tuple[dict[str, float], ...]
    notes: tuple[str, ...] = ()


def _order_id(portfolio_id: str, as_of: date, combo: ComboOrder, n: int) -> str:
    raw = "|".join(
        [portfolio_id, as_of.isoformat(), str(n), combo.structure, *sorted(combo.underlyings)]
    )
    return f"cmb-{hashlib.sha256(raw.encode()).hexdigest()[:16]}"


class StrategyDay:
    def __init__(
        self,
        run: OptionStrategyRun,
        data: OptionMarketData,
        as_of: date,
        *,
        paper: bool,
        base_currency: str = "USD",
        convert: Convert | None = None,
        synthetic: bool = False,
    ) -> None:
        self.run = run
        self.data = data
        self.as_of = as_of
        self.paper = paper
        self.base_currency = base_currency
        self.convert: Convert = convert or _same_currency
        self.strategy: OptionStrategy = run.build()
        self._synthetic = synthetic
        self._engine = OptionsBacktester(
            self.strategy,
            data,
            OptionsBacktestConfig(start=as_of, end=as_of, underlyings=run.underlyings),
        )

    @classmethod
    def load(
        cls,
        lake: DuckDBLake,
        run: OptionStrategyRun,
        as_of: date,
        *,
        paper: bool,
        base_currency: str,
        held: Sequence[str] = (),
    ) -> StrategyDay:
        """``held``: other underlyings the book still holds, so their
        options can be marked and settled."""
        from stonks.fx import load_fx_rates
        from stonks.options.store import OptionStore
        from stonks.options.synthetic import SYNTHETIC_SOURCE

        names = sorted({*run.underlyings, *held})
        fx = load_fx_rates(lake, ["EUR", "USD", base_currency], end=as_of)
        return cls(
            run,
            OptionMarketData.from_lake(lake, names, as_of, as_of),
            as_of,
            paper=paper,
            base_currency=base_currency,
            convert=lambda amount, source, target: fx.convert(amount, source, target, as_of),
            synthetic=SYNTHETIC_SOURCE
            in OptionStore(lake).sources(list(run.underlyings), as_of, as_of),
        )

    # ---- the day -------------------------------------------------------------------

    def spots(self) -> dict[str, float]:
        """The latest close of every known ticker, up to the day."""
        out: dict[str, float] = {}
        for ticker, series in self.data.closes.items():
            days = [d for d in series if d <= self.as_of]
            if days:
                out[ticker] = series[max(days)]
        return out

    @property
    def missing(self) -> tuple[str, ...]:
        """The underlyings with no price or no stored chain for the day."""
        return tuple(
            u
            for u in self.run.underlyings
            if (u, self.as_of) not in self.data.chains
            or self.as_of not in self.data.closes.get(u, {})
        )

    @property
    def status(self) -> DayStatus:
        if self.missing:
            return "no_quotes"
        return "synthetic" if self._synthetic else "ok"

    def marks(self, ledger: OptionLedger) -> dict[str, float]:
        return self._engine.marks_on(ledger, self.as_of, self.spots())

    def equity(self, ledger: OptionLedger) -> float:
        return ledger.value(self.spots(), self.marks(ledger))

    # ---- the decision --------------------------------------------------------------

    def book(
        self, state: SqliteState, account: Portfolio, initial_cash: float
    ) -> tuple[OptionLedger, tuple[str, ...]]:
        """The strategy's book, and what is worth telling about it."""
        pid = self.run.portfolio_id
        if self.paper:
            ledger = replay(state, pid, initial_cash, actions=self.data.actions, until=self.as_of)
            ledger.cash = account.cash  # the paper broker's, less any tax on dividends
            return ledger, ()
        ledger = replay(state, pid, 0.0, until=self.as_of, only_runs=True)
        gone = clip_to_account(ledger, account.positions)
        cash = self.convert(account.cash, self.base_currency, "USD")
        ledger.cash = max(cash or 0.0, 0.0)
        ledger.shares = {
            u: q for u in self.run.underlyings if (q := account.positions.get(u, 0.0)) > 0
        }
        notes = tuple(
            f"position {gid} changed outside the strategy, so it is left alone" for gid in gone
        )
        return ledger, notes

    def decide(self, state: SqliteState, account: Portfolio, initial_cash: float) -> Decision:
        ledger, notes = self.book(state, account, initial_cash)
        groups = tuple(dict(g.legs) for g in ledger.groups.values())
        if not self.run.running:
            return Decision((), groups, notes)
        if self.missing:
            text = f"no stored option quotes for {', '.join(self.missing)} on {self.as_of}"
            return Decision((), groups, (*notes, text))
        combos: list[ComboOrder] = []
        for n, combo in enumerate(self._engine.decide_on(ledger, self.as_of, self.equity(ledger))):
            new_id = _order_id(self.run.portfolio_id, self.as_of, combo, n)
            own_group = combo.group_id in (None, combo.client_id)
            combos.append(
                replace(
                    combo,
                    client_id=new_id,
                    group_id=new_id if own_group else combo.group_id,
                    # the ledger's strategy ids name registered stock strategies
                    strategy_id=None,
                    # the limit comes from the day's quotes, like every live order
                    net_limit=None,
                    tags={RUN_KEY: self.run.id, STRATEGY_KEY: self.run.strategy},
                )
            )
        return Decision(tuple(combos), groups, notes)


def _same_currency(amount: float, source: str, target: str) -> float | None:
    return amount if source == target else None
