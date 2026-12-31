"""An option strategy's book, rebuilt from the order ledger (REQ-LEAD-OPT-1).

The backtest keeps its book in an
:class:`~stonks.backtest.options_ledger.OptionLedger`. A daily run keeps nothing in memory: :func:`replay` walks
the portfolio's fills in order and gives the same ledger back, with the
position groups tied together by the orders the runs asked for
(``option_strategy_combos``). Strategies then decide on paper and live with
the same code as in the backtest.

Assignments and exercises were booked as an option fill at zero and a
stock fill at the strike (``events.py``), so they replay like any fill.
Cash dividends on held shares are added when the corporate actions are
given (paper: a broker reports its own cash).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from stonks.backtest.options_ledger import OptionLedger, PositionGroup
from stonks.core.corporate_actions import CorporateActions, Dividend, Split
from stonks.core.options import is_option_id, parse_contract_id
from stonks.options.live.strategy_runs import RunCombo, portfolio_combos
from stonks.store.state import SqliteState

_EPS = 1e-9


@dataclass(frozen=True)
class _Fill:
    day: date
    client_id: str
    ticker: str
    quantity: float
    price: float
    fee: float


def _fills(state: SqliteState, portfolio_id: str, until: date | None) -> list[_Fill]:
    rows = state.sql(
        "SELECT f.order_client_id, f.ticker, f.quantity, f.price, f.fee, f.filled_at, o.side"
        " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
        " WHERE f.portfolio_id = ? ORDER BY f.filled_at, f.id",
        [portfolio_id],
    )
    out: list[_Fill] = []
    for r in rows:
        day = date.fromisoformat(str(r["filled_at"])[:10])
        if until is not None and day > until:
            continue
        qty = float(r["quantity"]) * (1.0 if r["side"] == "buy" else -1.0)
        out.append(
            _Fill(
                day, r["order_client_id"], r["ticker"], qty, float(r["price"]), float(r["fee"] or 0)
            )
        )
    return out


def combo_of(client_id: str) -> str:
    """The combo a leg order belongs to (``<combo_id>:<n>``)."""
    return client_id.rsplit(":", 1)[0]


def replay(
    state: SqliteState,
    portfolio_id: str,
    cash: float,
    *,
    actions: CorporateActions | None = None,
    until: date | None = None,
    withholding: float = 0.0,
    only_runs: bool = False,
) -> OptionLedger:
    """The book after every fill of ``portfolio_id`` up to ``until``.

    ``only_runs``: only the fills of orders a run asked for, and what
    happened to those contracts later. A real account also holds what its
    owner bought, which no strategy may manage."""
    combos = portfolio_combos(state, portfolio_id)
    ledger = OptionLedger(cash=cash)
    fills = _fills(state, portfolio_id, until)
    dividends = _dividends(actions, {f.ticker for f in fills}, until)
    for fill in fills:
        while dividends and dividends[0][0] <= fill.day:
            day, ticker, amount = dividends.pop(0)
            ledger.apply_dividend(ticker, amount, day, withholding)
        combo = combos.get(combo_of(fill.client_id))
        if only_runs and combo is None and fill.ticker not in ledger.options:
            continue
        _apply(ledger, fill, combo)
    for day, ticker, amount in dividends:
        ledger.apply_dividend(ticker, amount, day, withholding)
    return ledger


def _dividends(
    actions: CorporateActions | None, tickers: set[str], until: date | None
) -> list[tuple[date, str, float]]:
    if actions is None:
        return []
    return sorted(
        (event.ex_date, ticker, event.amount)
        for ticker in tickers
        if not is_option_id(ticker)
        for event in actions.for_ticker(ticker)
        if isinstance(event, Dividend) and (until is None or event.ex_date <= until)
    )


def _apply(ledger: OptionLedger, fill: _Fill, combo: RunCombo | None) -> None:
    group = combo.group_id if combo is not None else ledger.group_of(fill.ticker)
    if combo is not None and combo.effect == "open" and combo.group_id not in ledger.groups:
        ledger.open_group(
            PositionGroup(
                group_id=combo.group_id,
                structure=combo.structure,
                legs={},
                opened_at=fill.day,
                strategy_id=combo.run_id,
            )
        )
    if is_option_id(fill.ticker):
        contract = parse_contract_id(fill.ticker)
        delta = ledger.fill_option(
            contract, fill.quantity, fill.price, fill.fee, fill.day, group_id=group
        )
    else:
        delta = ledger.fill_shares(
            fill.ticker, fill.quantity, fill.price, fill.fee, fill.day, group_id=group
        )
    if combo is not None and combo.effect == "open" and combo.group_id in ledger.groups:
        ledger.groups[combo.group_id].open_cost -= delta


def split_since(
    actions: CorporateActions, ledger: OptionLedger, since: date, until: date
) -> str | None:
    """A held underlying that split after ``since`` up to ``until``, or
    ``None``. The options exchange changes the contracts then, which a
    paper book cannot follow."""
    held = set(ledger.shares) | {ledger.contracts[c].underlying for c in ledger.options}
    for ticker in sorted(held):
        for event in actions.for_ticker(ticker):
            if isinstance(event, Split) and since < event.ex_date <= until:
                return ticker
    return None


def clip_to_account(ledger: OptionLedger, account: Mapping[str, float]) -> list[str]:
    """Drop the groups whose legs the real account no longer holds (closed
    by hand, say) and take the account's positions as they are. Returns the
    dropped group ids."""
    gone = [
        gid
        for gid, group in ledger.groups.items()
        if any(
            k in ledger.contracts
            and (q * account.get(k, 0.0) <= 0 or abs(account.get(k, 0.0)) < abs(q) - _EPS)
            for k, q in group.legs.items()
        )
    ]
    for gid in gone:
        del ledger.groups[gid]
    return gone
