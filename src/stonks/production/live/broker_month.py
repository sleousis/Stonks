"""A month of a live portfolio checked against the broker's statement
(REQ-LEAD-SEAL-7).

A month says **Checked against the broker** only when every fill, fee,
dividend and cash flow of that month matches the broker's own statement
(IBKR Flex, or any :class:`~stonks.execution.drift.BrokerStatement`).
Otherwise it says how many items differ, that it waits for a statement
that covers it, or that no statement covers it.

What counts as the portfolio's own:

- **Fills.** Executions whose id the ledger booked or whose order
  reference Stonks wrote. The owner's own trades in a shared account are
  left out, as in the end-of-day check (``execution/drift.py``). Each must
  match in quantity and price, and its commission must match the fee the
  ledger booked. A statement that gives no price or no commission for a
  fill proves nothing about it, so that differs too.
- **Dividends.** The ledger books a dividend on its ex-date and the broker
  pays it later, so a payment up to ``dividend_lag_days`` after the
  ex-date matches it, also across a month end. A payment is what arrived:
  the rows of one ticker and day added up, tax withheld included. A
  dividend the broker paid on a ticker Stonks traded and the ledger never
  booked differs.
- **Cash flows.** Each deposit and withdrawal the portfolio recorded must
  be in the statement within ``flow_lag_days``, and each one of the
  statement must be in the portfolio. The account may also hold the
  owner's own money, so the owner can say of a statement deposit that it is
  not this portfolio's (:func:`answer_flow`, kept for good). Until then it
  differs.

:func:`compare_month` is pure. :func:`check_closed_months` reads the
ledger, compares the months that ended and stores a row in
``broker_month_checks`` only when a month's result changed. The end-of-day
check calls it and never fails because of it.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from typing import Any, Literal, cast

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.execution.drift import BrokerStatement, StatementCash, StatementExecution
from stonks.production.live.practice import own_fills
from stonks.store.fills import AS_TRADED
from stonks.store.state import SqliteState

__all__ = [
    "MONTH_STATUSES",
    "LedgerDividend",
    "LedgerFill",
    "LedgerFlow",
    "MonthCheck",
    "MonthDifference",
    "MonthLedger",
    "MonthStatus",
    "MonthTolerances",
    "answer_flow",
    "can_answer",
    "check_closed_months",
    "compare_month",
    "flow_key",
    "load_ledger",
    "month_label",
    "month_marks",
    "months_enabled",
]

TABLE = "broker_month_checks"

MonthStatus = Literal["checked", "differs", "waiting", "no_statement"]
MONTH_STATUSES: tuple[str, ...] = ("checked", "differs", "waiting", "no_statement")
ItemKind = Literal["fill", "fee", "dividend", "cash_flow"]

_EPS = 1e-9
#: The key in ``compared`` for flows the portfolio never recorded.
UNCLAIMED = "unclaimed_flows"


@dataclass(frozen=True)
class LedgerFill:
    """A fill the ledger booked. ``quantity`` is signed (a sale is
    negative). ``fee`` is ``None`` while no commission is booked."""

    exec_id: str | None
    ticker: str
    quantity: float
    price: float
    fee: float | None
    fee_currency: str | None
    day: date


@dataclass(frozen=True)
class LedgerDividend:
    """A dividend the ledger booked on its ex-date (``amount`` in the
    dividend's own currency, as the broker pays it)."""

    ticker: str
    ex_date: date
    amount: float


@dataclass(frozen=True)
class LedgerFlow:
    """A deposit (positive) or withdrawal (negative) the portfolio recorded."""

    day: date
    amount: float


@dataclass(frozen=True)
class MonthLedger:
    """Everything the portfolio booked, over all months. ``refs`` are the
    order references Stonks wrote (client ids and broker references)."""

    fills: tuple[LedgerFill, ...] = ()
    dividends: tuple[LedgerDividend, ...] = ()
    flows: tuple[LedgerFlow, ...] = ()
    refs: frozenset[str] = frozenset()
    #: Statement deposits and withdrawals the owner said are not this
    #: portfolio's money (:func:`flow_key`).
    not_ours: frozenset[str] = frozenset()


@dataclass(frozen=True)
class MonthTolerances:
    """What is noise. The settings are ``[production.live.reconcile]``."""

    #: A commission difference up to this much.
    fee: float = 0.01
    #: A price difference up to this fraction of the price.
    price: float = 0.0001
    #: A dividend or cash flow difference up to this much.
    amount: float = 0.01
    #: Days from a dividend's ex-date to the latest payment that matches it.
    dividend_lag_days: int = 45
    #: Days a cash flow may sit apart from the statement's date.
    flow_lag_days: int = 5


@dataclass(frozen=True)
class MonthDifference:
    """One item of the month that does not match the statement."""

    kind: ItemKind
    #: The execution id, the ticker and date, or the date of the flow.
    key: str
    ours: float | None
    broker: float | None
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> MonthDifference:
        return cls(
            kind=cast(ItemKind, data["kind"]),
            key=str(data["key"]),
            ours=data.get("ours"),
            broker=data.get("broker"),
            detail=str(data.get("detail") or ""),
        )


@dataclass(frozen=True)
class MonthCheck:
    """The result for one calendar month (``YYYY-MM``)."""

    month: str
    status: MonthStatus
    #: How many items of each kind were compared.
    compared: Mapping[str, int] = field(default_factory=dict)
    differences: tuple[MonthDifference, ...] = ()
    #: Dividends whose payment the statements do not reach yet.
    pending: int = 0
    #: The last day the statements cover without a hole from the month's start.
    statement_to: date | None = None

    @property
    def unclaimed_flows(self) -> int:
        """Deposits and withdrawals on the statement that the portfolio
        never recorded. Each differs until the owner records it or says it
        is not this portfolio's money (:func:`answer_flow`)."""
        return int(self.compared.get(UNCLAIMED, 0))


def month_label(check: MonthCheck) -> str:
    """The words a month says, in English (the console translates)."""
    if check.status == "checked":
        return "Checked against the broker"
    if check.status == "differs":
        n = len(check.differences)
        return f"{n} item{'' if n == 1 else 's'} differ{'s' if n == 1 else ''} from the broker's statement"
    if check.status == "waiting":
        return "Waiting for the broker's statement"
    return "Not checked: no broker statement covers this month"


# ---- the pure comparison ---------------------------------------------------------------------


def _month_bounds(month: date) -> tuple[date, date]:
    start = month.replace(day=1)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt - timedelta(days=1)


def _root(ticker: str | None) -> str:
    text = (ticker or "").strip().upper()
    return text.rsplit(".", 1)[0] if "." in text else text


def _coverage(statements: Sequence[BrokerStatement]) -> list[tuple[date, date]]:
    """The days the statements cover, joined where they touch."""
    spans = sorted(
        (s.from_date, s.to_date)
        for s in statements
        if s.from_date is not None and s.to_date is not None and s.from_date <= s.to_date
    )
    merged: list[tuple[date, date]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1] + timedelta(days=1):
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _unique_executions(statements: Sequence[BrokerStatement]) -> list[StatementExecution]:
    seen: dict[str, StatementExecution] = {}
    for s in statements:
        for e in s.executions:
            seen.setdefault(e.exec_id, e)
    return list(seen.values())


def _unique_cash(statements: Sequence[BrokerStatement]) -> list[StatementCash]:
    """The statements' cash rows, each once. A row that two statements both
    list counts once. Two equal rows inside one statement are two payments."""
    first: dict[tuple[Any, ...], StatementCash] = {}
    most: Counter[tuple[Any, ...]] = Counter()
    for s in statements:
        here: Counter[tuple[Any, ...]] = Counter()
        for c in s.cash:
            key = (c.kind, c.amount, c.date, c.symbol, c.currency)
            first.setdefault(key, c)
            here[key] += 1
        most |= here
    return [first[key] for key in most.elements()]


@dataclass(frozen=True, eq=False)
class _Payment:
    """What arrived for one ticker on one day: its dividends less the tax
    withheld from them. Compared by identity."""

    symbol: str
    day: date
    amount: float


def _payments(rows: Iterable[StatementCash], held: set[str]) -> list[_Payment]:
    """Dividend and tax rows of the ``held`` tickers, added up per ticker
    and day. A payment and its reversal on the same day leave nothing."""
    totals: dict[tuple[str, date, str | None], float] = {}
    for c in rows:
        if c.kind not in ("dividend", "tax") or c.date is None or _root(c.symbol) not in held:
            continue
        key = (_root(c.symbol), c.date, c.currency)
        totals[key] = totals.get(key, 0.0) + c.amount
    return [
        _Payment(symbol, day, amount)
        for (symbol, day, _), amount in totals.items()
        if abs(amount) > _EPS
    ]


def flow_key(day: date, amount: float, currency: str | None, nth: int = 1) -> str:
    """Names one deposit or withdrawal of a statement, the ``nth`` of its
    equals on that day."""
    key = f"statement:{day.isoformat()}:{amount:.2f}:{currency or ''}"
    return key if nth == 1 else f"{key}:{nth}"


def compare_month(
    month: date,
    statements: Sequence[BrokerStatement],
    ledger: MonthLedger,
    tolerances: MonthTolerances,
) -> MonthCheck:
    """Compare every fill, fee, dividend and cash flow of ``month`` (any
    day of it) with the statements."""
    start, end = _month_bounds(month)
    label = f"{start:%Y-%m}"
    spans = _coverage(statements)
    covering = next((b for a, b in spans if a <= start <= b), None)
    if covering is None or covering < end:
        reaches_past = any(b >= end for _, b in spans)
        status: MonthStatus = "no_statement" if reaches_past and covering is None else "waiting"
        return MonthCheck(month=label, status=status, statement_to=covering)

    differences: list[MonthDifference] = []
    compared = {"fills": 0, "fees": 0, "dividends": 0, "cash_flows": 0, UNCLAIMED: 0}

    def inside(day: date | None) -> bool:
        return day is not None and start <= day <= end

    # ---- fills and fees
    executions = _unique_executions(statements)
    listed = {e.exec_id for e in executions}
    by_exec = {f.exec_id: f for f in ledger.fills if f.exec_id}
    for e in executions:
        f = by_exec.get(e.exec_id)
        if f is None and (e.order_ref or "") not in ledger.refs:
            continue
        # a row with no trade date is placed by the ledger's day, and in
        # every month when the ledger never booked it
        day = e.trade_date or (f.day if f is not None else start)
        if not inside(day):
            continue
        compared["fills"] += 1
        if f is None:
            differences.append(
                MonthDifference(
                    "fill",
                    e.exec_id,
                    None,
                    e.quantity,
                    f"the statement lists a fill of {e.symbol or 'an order'} that the ledger never booked",
                )
            )
            continue
        differences += _fill_differences(e, f, tolerances)
        compared["fees"] += 1
        differences += _fee_difference(e, f, tolerances)
    for f in ledger.fills:
        if not inside(f.day) or (f.exec_id and f.exec_id in listed):
            continue
        compared["fills"] += 1
        differences.append(
            MonthDifference(
                "fill",
                f.exec_id or f"{f.ticker} {f.day.isoformat()}",
                f.quantity,
                None,
                f"the ledger booked a {f.ticker} fill the statement does not list",
            )
        )

    # ---- dividends
    held = {_root(f.ticker) for f in ledger.fills} | {_root(d.ticker) for d in ledger.dividends}
    cash = _unique_cash(statements)
    paid = _payments(cash, held)
    matched, unmatched_ledger = _match_dividends(ledger.dividends, paid, tolerances)
    pending = 0
    for d in ledger.dividends:
        if not inside(d.ex_date):
            continue
        compared["dividends"] += 1
        if d in matched:
            continue
        near = unmatched_ledger.get(d)
        if near is not None:
            differences.append(
                MonthDifference(
                    "dividend",
                    f"{d.ticker} {d.ex_date.isoformat()}",
                    d.amount,
                    near.amount,
                    f"the ledger booked a {d.ticker} dividend of {d.amount:g}, "
                    f"the broker paid {near.amount:g}",
                )
            )
        elif d.ex_date + timedelta(days=tolerances.dividend_lag_days) > covering:
            pending += 1
        else:
            differences.append(
                MonthDifference(
                    "dividend",
                    f"{d.ticker} {d.ex_date.isoformat()}",
                    d.amount,
                    None,
                    f"the ledger booked a {d.ticker} dividend the broker never paid",
                )
            )
    claimed = {id(p) for p in (*matched.values(), *unmatched_ledger.values())}
    for p in paid:
        if not inside(p.day) or id(p) in claimed:
            continue
        compared["dividends"] += 1
        differences.append(
            MonthDifference(
                "dividend",
                f"{p.symbol} {p.day.isoformat()}",
                None,
                p.amount,
                f"the broker paid {p.amount:g} on {p.symbol} that the ledger never booked",
            )
        )

    # ---- cash flows
    deposits = [c for c in cash if c.kind == "deposit" and c.date is not None]
    used: set[int] = set()
    # every recorded flow takes its deposit, so one booked near a month's end
    # leaves none over for the next month
    for flow in sorted(ledger.flows, key=lambda x: x.day):
        hit = _match_flow(flow, deposits, used, tolerances)
        if hit is not None:
            used.add(hit)
        if not inside(flow.day):
            continue
        compared["cash_flows"] += 1
        if hit is None:
            differences.append(
                MonthDifference(
                    "cash_flow",
                    flow.day.isoformat(),
                    flow.amount,
                    None,
                    f"the statement has no {'deposit' if flow.amount > 0 else 'withdrawal'} "
                    f"of {abs(flow.amount):g} near {flow.day.isoformat()}",
                )
            )
    seen: Counter[str] = Counter()
    for i, c in enumerate(deposits):
        if i in used or c.date is None or not inside(c.date):
            continue
        compared[UNCLAIMED] += 1
        same = flow_key(c.date, c.amount, c.currency)
        seen[same] += 1
        key = flow_key(c.date, c.amount, c.currency, seen[same])
        if key in ledger.not_ours:
            continue
        differences.append(
            MonthDifference(
                "cash_flow",
                key,
                None,
                c.amount,
                f"the statement lists a {'deposit' if c.amount > 0 else 'withdrawal'} of"
                f" {abs(c.amount):g} on {c.date.isoformat()} that this portfolio never recorded",
            )
        )

    differences.sort(key=lambda d: (d.kind, d.key))
    if differences:
        status = "differs"
    elif pending:
        status = "waiting"
    else:
        status = "checked"
    return MonthCheck(
        month=label,
        status=status,
        compared=compared,
        differences=tuple(differences),
        pending=pending,
        statement_to=covering,
    )


def _fill_differences(
    e: StatementExecution, f: LedgerFill, tolerances: MonthTolerances
) -> list[MonthDifference]:
    if abs(f.quantity - e.quantity) > _EPS:
        return [
            MonthDifference(
                "fill",
                e.exec_id,
                f.quantity,
                e.quantity,
                f"the ledger booked {f.quantity:g} {f.ticker}, the statement says {e.quantity:g}",
            )
        ]
    if e.cash is None or abs(e.quantity) <= _EPS:
        return [
            MonthDifference(
                "fill",
                e.exec_id,
                f.price,
                None,
                f"the statement gives no price for the {f.ticker} fill",
            )
        ]
    price = abs(e.cash / e.quantity)
    if abs(price - f.price) > tolerances.price * max(price, _EPS) + _EPS:
        return [
            MonthDifference(
                "fill",
                e.exec_id,
                f.price,
                price,
                f"the ledger booked {f.ticker} at {f.price:g}, the statement says {price:g}",
            )
        ]
    return []


def _fee_difference(
    e: StatementExecution, f: LedgerFill, tolerances: MonthTolerances
) -> list[MonthDifference]:
    if e.commission is None:
        detail = f"the statement gives no commission for the {f.ticker} fill"
        return [MonthDifference("fee", e.exec_id, f.fee, None, detail)]
    if f.fee is None:
        detail = f"no commission booked, the statement says {e.commission:g}"
    elif e.commission_currency and f.fee_currency and e.commission_currency != f.fee_currency:
        detail = (
            f"the ledger booked the commission in {f.fee_currency}, "
            f"the statement in {e.commission_currency}"
        )
    elif abs(e.commission - f.fee) <= tolerances.fee + _EPS:
        return []
    else:
        detail = f"the ledger booked a commission of {f.fee:g}, the statement says {e.commission:g}"
    return [MonthDifference("fee", e.exec_id, f.fee, e.commission, detail)]


def _match_dividends(
    booked: Sequence[LedgerDividend],
    paid: Sequence[_Payment],
    tolerances: MonthTolerances,
) -> tuple[dict[LedgerDividend, _Payment], dict[LedgerDividend, _Payment]]:
    """Pair each booked dividend with a payment of the same ticker inside
    its window: first an equal amount, then the nearest other payment
    (which then differs). Returns ``(matched, paired with a different
    amount)``."""
    lag = timedelta(days=tolerances.dividend_lag_days)
    taken: set[int] = set()
    matched: dict[LedgerDividend, _Payment] = {}

    def window(d: LedgerDividend) -> list[_Payment]:
        return [
            p
            for p in paid
            if id(p) not in taken
            and p.symbol == _root(d.ticker)
            and d.ex_date <= p.day <= d.ex_date + lag
        ]

    ordered = sorted(booked, key=lambda d: (d.ex_date, d.ticker))
    for d in ordered:
        for p in window(d):
            if abs(p.amount - d.amount) <= tolerances.amount + _EPS:
                matched[d] = p
                taken.add(id(p))
                break
    different: dict[LedgerDividend, _Payment] = {}
    for d in ordered:
        if d in matched:
            continue
        candidates = window(d)
        if candidates:
            p = min(candidates, key=lambda x: x.day)
            different[d] = p
            taken.add(id(p))
    return matched, different


def _match_flow(
    flow: LedgerFlow,
    deposits: Sequence[StatementCash],
    used: set[int],
    tolerances: MonthTolerances,
) -> int | None:
    lag = timedelta(days=tolerances.flow_lag_days)
    best: tuple[int, int] | None = None
    for i, c in enumerate(deposits):
        if i in used or c.date is None or abs(c.date - flow.day) > lag:
            continue
        if abs(c.amount - flow.amount) > tolerances.amount + _EPS:
            continue
        gap = abs((c.date - flow.day).days)
        if best is None or gap < best[0]:
            best = (gap, i)
    return None if best is None else best[1]


# ---- reading the ledger and storing the marks -------------------------------------------------


def months_enabled(state: SqliteState) -> bool:
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE])
    return bool(rows)


def _has_table(state: SqliteState, name: str) -> bool:
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [name])
    return bool(rows)


def load_ledger(state: SqliteState, portfolio_id: str) -> MonthLedger:
    """Every fill, dividend, cash flow and order reference of the portfolio."""
    fills = tuple(
        LedgerFill(
            exec_id=r["broker_exec_id"],
            ticker=str(r["ticker"]),
            quantity=float(r["quantity"]) * (1.0 if r["side"] == "buy" else -1.0),
            price=float(r["price"]),
            fee=float(r["fee"] or 0.0) if r["fee_currency"] else None,
            fee_currency=r["fee_currency"],
            day=date.fromisoformat(str(r["filled_at"])[:10]),
        )
        for r in state.sql(
            f"SELECT f.broker_exec_id, f.ticker, {AS_TRADED}, f.fee, f.fee_currency,"
            " f.filled_at, o.side FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
            f" WHERE f.portfolio_id = ?{own_fills(state, portfolio_id)} ORDER BY f.id",
            [portfolio_id],
        )
    )
    refs: set[str] = set()
    for r in state.sql(
        "SELECT client_id, broker_ref FROM orders WHERE portfolio_id = ?", [portfolio_id]
    ):
        refs.add(str(r["client_id"]))
        if r["broker_ref"]:
            refs.add(str(r["broker_ref"]))
    dividends: tuple[LedgerDividend, ...] = ()
    if _has_table(state, "corporate_action_ledger"):
        dividends = tuple(
            LedgerDividend(
                ticker=str(r["ticker"]),
                ex_date=date.fromisoformat(str(r["ex_date"])[:10]),
                amount=float(r["cash_delta"]),
            )
            for r in state.sql(
                "SELECT ticker, ex_date, cash_delta FROM corporate_action_ledger"
                " WHERE portfolio_id = ? AND kind = 'dividend' AND cash_delta != 0"
                " ORDER BY ex_date, ticker",
                [portfolio_id],
            )
        )
    from stonks.insights.flows import recorded_flows

    # a flow recorded by mistake and taken back is no flow at all (REQ-BOOKS-CF-7)
    flows = tuple(
        LedgerFlow(day=f.day, amount=f.signed)
        for f in recorded_flows(state, portfolio_id)
        if f.reverses_id is None and f.reversed_by is None
    )
    return MonthLedger(
        fills=fills,
        dividends=dividends,
        flows=flows,
        refs=frozenset(refs),
        not_ours=_not_ours(state, portfolio_id),
    )


def _not_ours(state: SqliteState, portfolio_id: str) -> frozenset[str]:
    if not _has_table(state, "broker_flow_answers"):
        return frozenset()
    rows = state.sql(
        "SELECT flow_key FROM broker_flow_answers WHERE portfolio_id = ?", [portfolio_id]
    )
    return frozenset(str(r["flow_key"]) for r in rows)


def _first_month(state: SqliteState, portfolio_id: str) -> date | None:
    rows = (
        state.sql("SELECT created_at FROM portfolios WHERE id = ?", [portfolio_id])
        if _has_table(state, "portfolios")
        else []
    )
    try:
        return date.fromisoformat(str(rows[0]["created_at"])[:10]).replace(day=1)
    except (IndexError, ValueError):
        return None


def _latest(state: SqliteState, portfolio_id: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for r in state.sql(
        f"SELECT * FROM {TABLE} WHERE portfolio_id = ? ORDER BY month, id",
        [portfolio_id],
    ):
        out[str(r["month"])] = r
    return out


def _from_row(row: Any) -> MonthCheck:
    to = row["statement_to"]
    return MonthCheck(
        month=str(row["month"]),
        status=cast(MonthStatus, row["status"]),
        compared=json.loads(row["compared_json"]),
        differences=tuple(MonthDifference.from_dict(d) for d in json.loads(row["items_json"])),
        pending=int(row["pending"]),
        statement_to=date.fromisoformat(to) if to else None,
    )


def month_marks(state: SqliteState, portfolio_id: str) -> list[MonthCheck]:
    """The latest result of every month checked, the newest month first."""
    if not months_enabled(state):
        return []
    latest = _latest(state, portfolio_id)
    return [_from_row(latest[m]) for m in sorted(latest, reverse=True)]


def _months(first: date, last: date) -> Iterable[date]:
    m = first.replace(day=1)
    while m <= last:
        yield m
        m = (m + timedelta(days=32)).replace(day=1)


def check_closed_months(
    state: SqliteState,
    portfolio_id: str,
    statements: Sequence[BrokerStatement],
    tolerances: MonthTolerances,
    *,
    day: date,
    lookback_months: int = 3,
    clock: Clock = SYSTEM_CLOCK,
) -> list[MonthCheck]:
    """Compare the months that ended before ``day``, up to
    ``lookback_months`` back and never before the portfolio existed, and
    store each one whose result changed. Returns every month compared."""
    if not months_enabled(state) or lookback_months <= 0:
        return []
    last = day.replace(day=1) - timedelta(days=1)
    first = last.replace(day=1)
    for _ in range(lookback_months - 1):
        first = (first - timedelta(days=1)).replace(day=1)
    created = _first_month(state, portfolio_id)
    if created is not None and created > first:
        first = created
    if first > last:
        return []
    ledger = load_ledger(state, portfolio_id)
    latest = _latest(state, portfolio_id)
    now = clock.now().isoformat(timespec="seconds")
    out: list[MonthCheck] = []
    for month in _months(first, last):
        check = compare_month(month, statements, ledger, tolerances)
        out.append(check)
        before = latest.get(check.month)
        if before is not None and _same(_from_row(before), check):
            continue
        _store(state, portfolio_id, check, now)
    return out


def _store(state: SqliteState, portfolio_id: str, check: MonthCheck, now: str) -> None:
    state.execute(
        f"INSERT INTO {TABLE} (portfolio_id, month, status, differences, pending,"
        " compared_json, items_json, statement_to, checked_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            portfolio_id,
            check.month,
            check.status,
            len(check.differences),
            check.pending,
            json.dumps(dict(check.compared), sort_keys=True),
            json.dumps([d.to_dict() for d in check.differences], sort_keys=True),
            check.statement_to.isoformat() if check.statement_to else None,
            now,
        ],
    )


def can_answer(item: MonthDifference) -> bool:
    """Only a deposit or withdrawal of the statement may be somebody else's
    money. Every other item is a real difference."""
    return item.kind == "cash_flow" and item.ours is None and item.key.startswith("statement:")


def answer_flow(
    state: SqliteState,
    portfolio_id: str,
    month: str,
    key: str,
    *,
    actor: str,
    clock: Clock = SYSTEM_CLOCK,
) -> MonthCheck:
    """The owner says a deposit or withdrawal of the statement is not this
    portfolio's money. The answer is kept for good and the month gets a new
    result without the item. Raises ``ValueError`` when the month holds no
    such item."""
    current = next((m for m in month_marks(state, portfolio_id) if m.month == month), None)
    item = next((d for d in current.differences if d.key == key), None) if current else None
    if current is None or item is None or not can_answer(item):
        raise ValueError(f"{month} has no such deposit or withdrawal to answer for")
    left = tuple(d for d in current.differences if d is not item)
    status: MonthStatus = "differs" if left else "waiting" if current.pending else "checked"
    after = replace(current, differences=left, status=status)
    now = clock.now().isoformat(timespec="seconds")
    with state.transaction():
        state.execute(
            "INSERT OR IGNORE INTO broker_flow_answers (portfolio_id, flow_key, actor, created_at)"
            " VALUES (?, ?, ?, ?)",
            [portfolio_id, key, actor, now],
        )
        _store(state, portfolio_id, after, now)
    return after


def _same(a: MonthCheck, b: MonthCheck) -> bool:
    return (a.status, a.differences, a.pending, dict(a.compared)) == (
        b.status,
        b.differences,
        b.pending,
        dict(b.compared),
    )
