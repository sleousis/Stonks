"""Checks the engine runs on its books before it starts (owner decisions
of 2026-12-06).

- **Delayed quotes stay off real money** (ADV5, REQ-ADV-IRISK-8).
  ``[streaming] accept_delayed_quotes = true`` builds bars from quotes
  about 15 minutes old. That is allowed for paper books, which then carry
  the delayed-data label, and refused when any engine book trades real
  money: its portfolio stands at a real-money stage, or its broker is a
  live IBKR gateway.
- **One sleeve owns each ticker** (ADV10, REQ-ADV-ENGINE-14). An engine
  book may share its portfolio with the daily trading run. Then the book
  names its tickers (``[[engine.books]] tickers``): the book owns them,
  and the daily trading run leaves them alone in that portfolio. A shared
  portfolio whose engine book names no tickers has no owner for the
  overlap, so the engine refuses to start.

- **The broker's day trading rule** (REQ-ADV-ENGINE-12, REQ-LEAD-INTRA-6).
  An intraday book day trades every day, so its margin account must fit the
  rule its broker applies today (``accounts/rules/day_trading.py``). Under
  the old pattern day trader rule a margin account needs a threshold
  (25,000 USD, the account rules' ``pdt_equity_threshold``). Under the
  intraday margin standard it must cover its maintenance margin. With no
  day trading rule nothing is checked. A book that does not fit is refused
  when the engine is turned on and when it starts, and the sentence names
  the rule.

All raise :class:`EngineBookError` with a plain sentence. The checks read
the state DB only.

- **The same limits as the daily run** (:func:`book_risk`). An engine book
  is sized with its portfolio's limits built the way ``load_tick_plan``
  builds them (``BookSpec.for_portfolio``): the global caps tightened by
  the owner's and the portfolio's, and each followed strategy's own on top.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from typing import TYPE_CHECKING, Any

from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.core.corporate_actions import CorporateActions
from stonks.logging import get_logger
from stonks.production.rules._account_settings import AccountRulesSettings
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.config import RiskPolicy

_log = get_logger("stonks.engine.book_checks")

#: Follow modes in which the daily trading run trades a portfolio.
DAILY_TRADING_MODES: tuple[str, ...] = ("paper", "approve", "auto")


class EngineBookError(ValueError):
    """An engine book setup the engine refuses to start with."""


def real_money_portfolios(state: SqliteState, portfolio_ids: Iterable[str]) -> list[str]:
    """The portfolios among ``portfolio_ids`` at a real-money stage."""
    from stonks.production.live.stages import REAL_MONEY, get_stage

    return sorted({p for p in portfolio_ids if get_stage(state, p) in REAL_MONEY})


def check_delayed_quotes(
    accept_delayed: bool,
    state: SqliteState,
    books: Sequence[Any],
    *,
    real_money_brokers: Iterable[str] = (),
) -> bool:
    """Refuse delayed quotes when a book trades real money. ``books`` carry
    ``id`` and ``portfolio_id``. ``real_money_brokers``: ids of books whose
    broker trades real money. Returns whether the books run on delayed
    data (the label the status shows)."""
    if not accept_delayed:
        return False
    live = set(real_money_portfolios(state, (b.portfolio_id for b in books)))
    brokers = set(real_money_brokers)
    refused = sorted(b.id for b in books if b.portfolio_id in live or b.id in brokers)
    if refused:
        raise EngineBookError(
            "delayed quotes are refused for real-money engine books: "
            f"{', '.join(refused)}. Turn off [streaming] accept_delayed_quotes, or keep "
            "these books on paper."
        )
    return True


def daily_portfolios(state: SqliteState, portfolio_ids: Iterable[str]) -> set[str]:
    """Portfolios among ``portfolio_ids`` the daily trading run trades: an
    enabled, unpaused follow in paper, approve or auto mode."""
    wanted = sorted(set(portfolio_ids))
    if not wanted:
        return set()
    marks = ",".join("?" for _ in wanted)
    modes = ",".join("?" for _ in DAILY_TRADING_MODES)
    rows = state.sql(
        f"SELECT DISTINCT portfolio_id FROM subscriptions WHERE portfolio_id IN ({marks})"
        f" AND enabled = 1 AND mode IN ({modes}) AND paused_reason IS NULL",
        [*wanted, *DAILY_TRADING_MODES],
    )
    return {r["portfolio_id"] for r in rows}


def check_sleeves(state: SqliteState, books: Sequence[Any]) -> dict[str, frozenset[str]]:
    """Refuse a portfolio shared with the daily trading run whose engine
    book names no tickers. ``books`` carry ``id``, ``portfolio_id`` and
    ``tickers``. Returns the engine sleeve of each shared portfolio."""
    shared = daily_portfolios(state, (b.portfolio_id for b in books))
    missing = sorted(b.id for b in books if b.portfolio_id in shared and not b.tickers)
    if missing:
        raise EngineBookError(
            "these engine books share their portfolio with the daily trading run but name "
            f"no tickers: {', '.join(missing)}. List the tickers each book owns "
            "([[engine.books]] tickers), so every ticker has one owner."
        )
    return {b.portfolio_id: frozenset(b.tickers) for b in books if b.portfolio_id in shared}


def reported_account(broker: Any) -> tuple[float | None, float | None]:
    """``(equity, spare margin)`` of the account as ``broker`` reports it,
    ``None`` for what it does not say. Spare margin is the equity above the
    maintenance margin: below 0 the account is short of margin."""
    read = getattr(broker, "fetch_account", None)
    if not callable(read):
        return None, None
    try:
        account: Any = read()
        equity = float(account.equity)
    except Exception as exc:
        _log.warning("engine.account_equity_unread", error=str(exc))
        return None, None
    spare = getattr(account, "excess_liquidity", None)
    if spare is None:
        maintenance = getattr(account, "maintenance_margin", None)
        spare = None if maintenance is None else equity - float(maintenance)
    return equity, None if spare is None else float(spare)


def simulated_equity(
    state: SqliteState,
    portfolio_id: str,
    initial_cash: float,
    actions: CorporateActions | None,
    *,
    on: date,
) -> float:
    """What a simulated book is worth on day ``on``: its starting cash and
    its fills, each holding at its last fill price. ``actions`` as in
    ``ownership.owned_positions``."""
    from stonks.engine.recovery import ledger_fills, ledger_portfolio

    book = ledger_portfolio(state, portfolio_id, initial_cash, actions, on=on)
    last = {f.ticker: f.price for f in ledger_fills(state, portfolio_id, actions, on=on)}
    return book.cash + sum(qty * last.get(t, 0.0) for t, qty in book.positions.items())


def check_day_trading(
    state: SqliteState,
    books: Sequence[Any],
    rules: AccountRulesSettings,
    actions: CorporateActions | None,
    *,
    on: date,
    equity: Mapping[str, float | None] | None = None,
    spare: Mapping[str, float | None] | None = None,
) -> None:
    """Refuse a book whose margin account does not fit the day trading rule
    its broker applies on day ``on``, and name the rule. ``actions``: the
    lake's splits for a simulated book's fills, ``None`` when the lake was
    not read.
    ``equity`` and ``spare`` (margin): what the broker reports per book id
    (``None``: it did not say, which refuses, since the rule then may
    apply). A broker book missing from them is not judged yet: its broker
    was not asked."""
    from stonks.accounts.rules.day_trading import day_trading_rule, rule_confirmed
    from stonks.accounts.rules.profiles import get_profile

    for book in books:
        profile = get_profile(state, book.portfolio_id)
        rule = day_trading_rule(profile, on)
        if rule == "pattern_day_trader":
            if book.broker == "simulated":
                value: float | None = simulated_equity(
                    state, book.portfolio_id, book.initial_cash, actions, on=on
                )
            elif equity is not None and book.id in equity:
                value = equity[book.id]
            else:
                continue
            _check_old_count(book.id, value, rules, confirmed=rule_confirmed(profile))
        elif (
            rule == "intraday_margin"
            # a simulated book buys with its own cash, so it owes no margin
            and book.broker != "simulated"
            and spare is not None
            and book.id in spare
        ):
            _check_intraday_margin(book.id, spare[book.id])


def _check_old_count(
    book_id: str, value: float | None, rules: AccountRulesSettings, *, confirmed: bool
) -> None:
    threshold = rules.pdt_equity_threshold
    if value is not None and value >= threshold:
        return
    has = (
        f"the account has {value:,.0f}"
        if value is not None
        else "the broker did not report the account's value"
    )
    more = (
        "Add money, change the account profile to a cash account, or remove the book."
        if confirmed
        else "Ask your broker which rule it applies to this account today and save the answer in "
        "the account profile, add money, or remove the book."
    )
    raise EngineBookError(
        f"intraday book {book_id} would day trade on a margin account, and {has}. The old "
        f"pattern day trader rule needs at least {threshold:,.0f} USD. {more}"
    )


def _check_intraday_margin(book_id: str, spare: float | None) -> None:
    if spare is not None and spare >= 0:
        return
    has = (
        f"the account is {-spare:,.0f} short of its maintenance margin"
        if spare is not None
        else "the broker did not report the account's margin"
    )
    raise EngineBookError(
        f"intraday book {book_id} falls under the intraday margin standard, and {has}. Add money "
        "or close positions first, or remove the book."
    )


def check_real_money_gate(state: SqliteState, books: Sequence[Any]) -> None:
    """Refuse a real-money book whose paper sessions do not pass the
    intraday checklist yet (REQ-LEAD-INTRA-4)."""
    from stonks.production.live.intraday_gate import real_money_problem

    if problem := real_money_problem(state, books):
        raise EngineBookError(problem)


def config_problem(settings: Any, state: SqliteState) -> str | None:
    """Why the engine would refuse its books, in plain words, or ``None``.
    Reads the state DB only, so no broker is asked."""
    books = settings.engine.books
    try:
        check_sleeves(state, books)
        rules = settings.production.risk.rules.account_rules
        check_day_trading(state, books, rules, None, on=today(SYSTEM_CLOCK))
        check_delayed_quotes(settings.streaming.accept_delayed_quotes, state, books)
        check_real_money_gate(state, books)
    except EngineBookError as exc:
        text = str(exc)
        return text[:1].upper() + text[1:]
    return None


def engine_sleeves(engine: Any) -> dict[str, frozenset[str]]:
    """The tickers each engine book owns in its portfolio, from ``[engine]``
    (none while the engine is off). The daily trading run leaves them
    alone in that portfolio."""
    if not getattr(engine, "enabled", False):
        return {}
    return {b.portfolio_id: frozenset(b.tickers) for b in engine.books if b.tickers}


def book_risk(
    state: SqliteState, portfolio_id: str, strategies: Iterable[str], base: RiskPolicy
) -> tuple[RiskPolicy, dict[str, RiskPolicy]]:
    """``(the book's risk, each strategy's risk)`` for an engine book of
    ``portfolio_id`` trading ``strategies``: ``base`` tightened by the
    owner's and the portfolio's limits, and a strategy the portfolio
    follows tightened again by that follow's own. A portfolio the state DB
    does not have keeps ``base``. The intraday rules are always on: a limit
    ``base`` leaves off gets its default (REQ-LEAD-INTRA-3)."""
    from stonks.accounts.book import BookSpec
    from stonks.accounts.models import Portfolio, Subscription
    from stonks.engine.book_defaults import with_intraday_defaults

    base = with_intraday_defaults(base)
    rows = state.sql(
        "SELECT p.*, u.risk_policy_json AS owner_risk_json FROM portfolios p"
        " LEFT JOIN users u ON u.id = p.owner_id WHERE p.id = ?",
        [portfolio_id],
    )
    if not rows:
        return base, {}
    portfolio = Portfolio.from_row(rows[0])
    subs = [
        Subscription.from_row(r)
        for r in state.sql("SELECT * FROM subscriptions WHERE portfolio_id = ?", [portfolio_id])
    ]
    spec = BookSpec.for_portfolio(
        portfolio,
        subs,
        global_risk=base,
        default_initial_cash=0.0,
        owner_risk=json.loads(rows[0]["owner_risk_json"] or "{}") or None,
    )
    names = set(strategies)
    return spec.risk, {k: v for k, v in spec.risk_overrides.items() if k in names}
