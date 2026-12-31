"""What the live safeguards see of a book at a real broker (roadmap 19.6).

:class:`LiveContext` rides on ``RiskContext.live``. It is ``None`` in
backtests and paper books, and every live rule then does nothing, so
backtests stay identical.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from stonks.accounts.rules import AccountRuleInputs, InstrumentFacts
from stonks.execution.borrow import BorrowSource
from stonks.execution.brokers.base import (
    AccountReader,
    LiveAccountState,
    MarginPreviewer,
    MarketOrdersOnly,
    Quote,
    QuoteSource,
    refuses_stops,
)
from stonks.fx import FxRates
from stonks.logging import get_logger
from stonks.production.ledger import ledger_columns
from stonks.production.live.stages import LiveStage, get_stage
from stonks.production.live.trades import ClosedTrade, closed_trades
from stonks.production.rules._account_settings import AccountRulesSettings
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.live.context")


@dataclass(frozen=True)
class LiveContext:
    portfolio_id: str
    #: The amount the owner lets Stonks trade in this portfolio, in the
    #: portfolio's currency when built with one. ``None``: no allocation set, nothing opens.
    allocation: float | None = None
    #: The portfolio's live stage (roadmap 19.9). The safeguards run at
    #: every stage, so the broker paper soak exercises them.
    stage: LiveStage = "sim_paper"
    #: The account as the broker reports it (``None`` when it could not be
    #: read: rules that need it refuse opening orders).
    account: LiveAccountState | None = None
    #: Snapshots for the tickers of the run's orders.
    quotes: Mapping[str, Quote] = field(default_factory=dict[str, Quote])
    #: Notional of the opening orders already sent today: by this
    #: portfolio, by every portfolio of its owner, and by everyone. In the
    #: portfolio's currency when built with one (REQ-PORT-PRE-15).
    sent_today: float = 0.0
    sent_today_user: float = 0.0
    sent_today_global: float = 0.0
    #: The owner's own positions in a shared account (never traded, never
    #: counted as the book's, BE-02).
    external_positions: Mapping[str, float] = field(default_factory=dict[str, float])
    #: The account rules engine's inputs (profile, settlement ledger,
    #: day trades, ...). ``None``: the ``account_rules`` rule refuses opens.
    account_rules: AccountRuleInputs | None = None
    #: The book's recently closed trades, for the protections.
    closed_trades: Sequence[ClosedTrade] = ()
    #: Why today's sent notional has no value in the portfolio's currency
    #: (a missing or old FX rate, the pair named). The day caps then leave
    #: no room (REQ-EXEC-SAFE-14).
    sent_problem: str | None = None
    #: Why the allocation or the account's value has no value in the
    #: portfolio's currency. Nothing opens then (REQ-EXEC-SAFE-14).
    allocation_problem: str | None = None
    #: The portfolio's currency per unit of the account's.
    account_rate: float = 1.0
    #: The broker rests no limit or stop order (``MarketOrdersOnly``): the
    #: price band keeps orders market (REQ-PORT-PRE-4).
    market_orders_only: bool = False
    #: The broker says it cannot hold a protective stop, so stops that are
    #: on do not act there and a losing exit is the only stop-out a book
    #: can have (REQ-EXEC-DOWN-10).
    refuses_stops: bool = False
    #: The first real orders at an exchange with no test account: the most
    #: each ticker's opening order may be (``None``: not held,
    #: REQ-LEAD-COIN-18).
    first_order_sizes: Mapping[str, float] | None = None

    def room_left(self, cap: float | None, sent: float) -> float | None:
        """What is left of a daily ``cap`` after ``sent`` (``None``: no cap)."""
        return None if cap is None else max(cap - sent, 0.0)


# ---- building one ----------------------------------------------------------------


class LocateMap(Mapping[str, float | None]):
    """The broker's locate as the account rules read it (roadmap 19.13):
    ``ticker in m`` when the broker can lend the ticker today, ``m[ticker]``
    the shares it can lend (``None``: no stated limit). The broker is asked
    only for the tickers a rule looks up, once each. No answer is no
    locate, so no short."""

    def __init__(self, source: BorrowSource, day: date) -> None:
        self._source = source
        self._day = day
        self._answers: dict[str, tuple[bool, float | None]] = {}

    def _answer(self, ticker: str) -> tuple[bool, float | None]:
        if ticker not in self._answers:
            try:
                quote = self._source.quote(ticker, self._day)
            except Exception as exc:  # no answer: no locate
                _log.warning("live.locate_failed", ticker=ticker, error=str(exc))
                quote = None
            if quote is None or not quote.shortable:
                self._answers[ticker] = (False, None)
            else:
                self._answers[ticker] = (True, quote.available_shares)
        return self._answers[ticker]

    def __getitem__(self, ticker: str) -> float | None:
        ok, shares = self._answer(ticker)
        if not ok:
            raise KeyError(ticker)
        return shares

    def __contains__(self, ticker: object) -> bool:
        return isinstance(ticker, str) and self._answer(ticker)[0]

    def __iter__(self) -> Iterator[str]:
        return iter([t for t, (ok, _) in self._answers.items() if ok])

    def __len__(self) -> int:
        return sum(1 for ok, _ in self._answers.values() if ok)


def _broker_today(broker: object, fallback: date) -> date:
    from stonks.core.clock import today

    clock = getattr(broker, "clock", None)
    return today(clock) if clock is not None else fallback


def margin_capabilities(
    broker: object | None, lake: Any, as_of: date
) -> tuple[Any, Mapping[str, float | None] | None]:
    """``(what-if, locate)`` of a margin account's broker: its what-if
    margin preview and its locate (with the lake's borrow fees), each
    ``None`` when the broker has none (roadmap 19.13)."""
    from stonks.production.financing import broker_borrow_source

    preview = broker.what_if if isinstance(broker, MarginPreviewer) else None
    source = broker_borrow_source(broker, lake)
    locate = LocateMap(source, _broker_today(broker, as_of)) if source is not None else None
    return preview, locate


def sent_notional_today(
    state: SqliteState,
    day: date,
    *,
    portfolio_ids: Sequence[str] | None = None,
    to_book: Callable[[str, float], float | None] | None = None,
) -> float:
    """Notional of the opening orders created on ``day`` that were not
    rejected or cancelled: of ``portfolio_ids``, or of everyone (``None``).
    An order is valued at its limit, else its decision price.

    ``to_book(ticker, amount)`` converts each ticker's notional (in its own
    currency) into the book's (REQ-PORT-PRE-15). An amount it cannot
    convert makes the total unknown, so it is infinite and the day caps
    leave no room (fail closed)."""
    cols = ledger_columns(state, "orders")
    price = (
        "COALESCE(limit_price, decision_price, 0)"
        if "decision_price" in cols
        else ("COALESCE(limit_price, 0)")
    )
    opening = (
        "(position_effect = 'open' OR (position_effect IS NULL AND side = 'buy'))"
        if "position_effect" in cols
        else "side = 'buy'"
    )
    sql = (
        f"SELECT ticker, COALESCE(SUM(quantity * {price}), 0) AS notional FROM orders"
        f" WHERE substr(created_at, 1, 10) = ? AND {opening}"
        " AND status NOT IN ('rejected', 'cancelled')"
    )
    params: list[Any] = [day.isoformat()]
    if portfolio_ids is not None:
        if not portfolio_ids or "portfolio_id" not in cols:
            return 0.0
        sql += f" AND portfolio_id IN ({','.join('?' for _ in portfolio_ids)})"
        params += list(portfolio_ids)
    total = 0.0
    for row in state.sql(sql + " GROUP BY ticker", params):
        amount = float(row["notional"])
        if to_book is not None and amount:
            converted = to_book(str(row["ticker"]), amount)
            if converted is None:
                _log.warning("live.sent_notional_unconverted", ticker=row["ticker"])
                return math.inf
            amount = converted
        total += amount
    return total


def book_converter(
    state: SqliteState,
    lake: Any,
    day: date,
    currency: str | None,
    problems: list[str] | None = None,
) -> Callable[[str, float], float | None] | None:
    """``to_book`` for :func:`sent_notional_today`: a ticker's notional in
    ``currency`` at the rate known on ``day`` (P12), ``None`` when no rate
    gives it or the rate is too old for a cap (REQ-EXEC-SAFE-14). Each pair
    that failed is named in ``problems``. ``None`` without a currency or a
    lake (nothing converted)."""
    if not currency or lake is None:
        return None
    from stonks.fx import load_fx_rates
    from stonks.fx.freshness import convert_fresh
    from stonks.fx.units import instrument_currencies

    named = problems if problems is not None else []
    target = currency.upper()
    rows = state.sql(
        "SELECT DISTINCT ticker FROM orders WHERE substr(created_at, 1, 10) = ?",
        [day.isoformat()],
    )
    try:
        currencies = instrument_currencies(lake, [str(r["ticker"]) for r in rows])
        foreign = {c for c in currencies.values() if c != target}
        fx = load_fx_rates(lake, {*foreign, target}, end=day) if foreign else FxRates([])
    except Exception as exc:  # unreadable: nothing can be valued, so nothing opens
        _log.warning("live.book_fx_unreadable", currency=target, error=str(exc))
        named.append(f"the FX rates to {target} could not be read")
        return lambda _ticker, _amount: None

    def convert(ticker: str, amount: float) -> float | None:
        source = currencies.get(ticker)
        if source is None or source == target:
            return amount
        value, problem = convert_fresh(fx, amount, source, target, day)
        if problem is not None and problem not in named:
            named.append(problem)
        return value

    return convert


def _into_book(
    lake: Any, amount: float, source: str, currency: str | None, day: date
) -> tuple[float, str | None]:
    """``(amount in the book's currency, why it has none)``. Without a book
    currency the amount stays as it is."""
    target = (currency or "").upper()
    if not target or not source or source.upper() == target:
        return amount, None
    from stonks.fx import load_fx_rates
    from stonks.fx.freshness import convert_fresh

    try:
        fx = load_fx_rates(lake, {source, target}, end=day) if lake is not None else FxRates([])
    except Exception as exc:  # unreadable: the amount cannot be compared
        _log.warning("live.allocation_fx_unreadable", currency=target, error=str(exc))
        fx = FxRates([])
    value, problem = convert_fresh(fx, amount, source, target, day)
    return (amount, problem) if value is None else (value, None)


def owner_portfolios(state: SqliteState, portfolio_id: str) -> list[str]:
    """Every portfolio of ``portfolio_id``'s owner (itself when unknown)."""
    rows = state.sql(
        "SELECT id FROM portfolios WHERE owner_id = (SELECT owner_id FROM portfolios WHERE id = ?)",
        [portfolio_id],
    )
    return [r["id"] for r in rows] or [portfolio_id]


def instrument_facts(lake: Any, tickers: Sequence[str]) -> dict[str, InstrumentFacts]:
    """Security type, ISIN, currency and the latest shares outstanding per
    ticker from the lake (missing tickers are left out)."""
    if lake is None or not tickers:
        return {}
    df = lake.sql(
        "SELECT i.id, i.security_type, i.isin, i.currency,"
        " (SELECT s.shares FROM shares_outstanding s WHERE s.ticker = i.id"
        "  ORDER BY s.date DESC LIMIT 1) AS shares"
        " FROM instruments i WHERE i.id = ANY(?)",
        [list(tickers)],
    )
    out: dict[str, InstrumentFacts] = {}
    for row in df.itertuples(index=False):
        shares = row.shares
        out[str(row.id)] = InstrumentFacts(
            security_type=row.security_type if isinstance(row.security_type, str) else None,
            isin=row.isin if isinstance(row.isin, str) else None,
            currency=row.currency if isinstance(row.currency, str) else None,
            shares_outstanding=float(shares) if shares is not None and shares == shares else None,
        )
    return out


def _account_fx(
    state: SqliteState,
    portfolio_id: str,
    as_of: date,
    lake: Any,
    currencies: Iterable[str | None],
) -> FxRates | None:
    """The FX rates the account rules need: the account's cash, the sales not
    settled yet and commissions, each in its own currency. ``currencies``
    names the account's and the instruments'. ``None`` with no lake, or when
    all of it is in one currency."""
    from stonks.accounts.rules.settlement import fee_currencies
    from stonks.fx import load_fx_rates, normalize_currency

    codes = {*fee_currencies(state, portfolio_id, as_of), *(c for c in currencies if c)}
    if lake is None or len({normalize_currency(c)[0] for c in codes}) < 2:
        return None
    try:
        return load_fx_rates(lake, codes, end=as_of)
    except Exception as exc:  # no rates: an amount in another currency has no value
        _log.warning("live.account_fx_unreadable", portfolio_id=portfolio_id, error=str(exc))
        return None


def build_live_context(
    state: SqliteState,
    portfolio_id: str,
    as_of: date,
    *,
    broker: object | None = None,
    tickers: Sequence[str] = (),
    lake: Any = None,
    account_settings: AccountRulesSettings | None = None,
    stage: LiveStage | None = None,
    external_positions: Mapping[str, float] | None = None,
    shortable: Mapping[str, float | None] | None = None,
    currency: str | None = None,
) -> LiveContext:
    """The live context of ``portfolio_id`` for a run that executes on
    ``as_of``. The broker's account and quotes are read through its
    optional capabilities (``AccountReader``, ``QuoteSource``). A read that
    fails leaves the field empty: the rules then refuse to open. ``stage``
    defaults to the portfolio's stored stage. ``currency``: the
    portfolio's, which today's sent notional, the allocation and the
    account's value are stated in (REQ-PORT-PRE-15, REQ-EXEC-SAFE-14);
    ``None`` converts nothing."""
    from stonks.accounts.rules.inputs import load_account_inputs
    from stonks.accounts.rules.profiles import get_profile
    from stonks.accounts.rules.settlement import recent_tickers
    from stonks.production.live.allocation import get_allocation
    from stonks.production.live.first_orders import first_order_sizes

    account: LiveAccountState | None = None
    if isinstance(broker, AccountReader):
        try:
            account = broker.fetch_account()
        except Exception as exc:
            _log.warning("live.account_unreadable", portfolio_id=portfolio_id, error=str(exc))
    quotes: dict[str, Quote] = {}
    if isinstance(broker, QuoteSource) and tickers:
        try:
            quotes = dict(broker.quotes(list(tickers)))
        except Exception as exc:
            _log.warning("live.quotes_unreadable", portfolio_id=portfolio_id, error=str(exc))
    allocation = get_allocation(state, portfolio_id)
    margin_preview = None
    profile = get_profile(state, portfolio_id)
    if profile is not None and profile.account_type == "margin":
        # 19.13: a margin book's buying power comes from the broker's
        # what-if and its short sales from the broker's locate
        margin_preview, locate = margin_capabilities(broker, lake, as_of)
        if shortable is None and profile.allow_short:
            shortable = locate
    # a ticker sold in the last days is often held no more, but its proceeds
    # are part of the account's cash
    facts = instrument_facts(lake, sorted({*tickers, *recent_tickers(state, portfolio_id, as_of)}))
    account_currency = getattr(account, "currency", None)
    base = profile.base_currency if profile is not None else currency
    inputs = load_account_inputs(
        state,
        portfolio_id,
        as_of,
        account_settings or AccountRulesSettings(),
        account=account,
        instruments=facts,
        shortable=shortable,
        fx=_account_fx(
            state,
            portfolio_id,
            as_of,
            lake,
            [base, account_currency, *(f.currency for f in facts.values())],
        ),
        margin_preview=margin_preview,
    )
    sent_problems: list[str] = []
    to_book = book_converter(state, lake, as_of, currency, sent_problems)
    amount: float | None = None
    account_rate, problem = 1.0, None
    if allocation is not None:
        amount, problem = _into_book(lake, allocation.amount, allocation.currency, currency, as_of)
    if account is not None:
        account_rate, account_problem = _into_book(
            lake, 1.0, account_currency or "", currency, as_of
        )
        problem = problem or account_problem
    return LiveContext(
        portfolio_id=portfolio_id,
        allocation=amount,
        allocation_problem=problem,
        account_rate=account_rate,
        stage=stage or get_stage(state, portfolio_id),
        account=account,
        quotes=quotes,
        sent_today=sent_notional_today(state, as_of, portfolio_ids=[portfolio_id], to_book=to_book),
        sent_today_user=sent_notional_today(
            state, as_of, portfolio_ids=owner_portfolios(state, portfolio_id), to_book=to_book
        ),
        sent_today_global=sent_notional_today(state, as_of, to_book=to_book),
        sent_problem=sent_problems[0] if sent_problems else None,
        external_positions=dict(external_positions or {}),
        account_rules=inputs,
        closed_trades=tuple(closed_trades(state, portfolio_id, as_of)),
        market_orders_only=isinstance(broker, MarketOrdersOnly) and broker.market_orders_only,
        refuses_stops=refuses_stops(broker) is not None,
        first_order_sizes=first_order_sizes(broker, tickers) if broker is not None else None,
    )
