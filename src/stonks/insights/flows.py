"""A portfolio's external cash flows (roadmap 20.5): deposits and
withdrawals recorded on a simulated book (``portfolio_cash_flows``) plus
the ones a broker sync brought in (``broker_activities``). Dividends,
interest and fees are not external flows: they stay inside the return.

Each flow carries its own currency and the currency of the account it
landed in. :func:`external_flows` converts a flow in another currency to
the account currency with :class:`stonks.fx.FxRates` and never guesses a
missing rate."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date
from typing import Any

from stonks.fx import FxRateMissing, FxRates, normalize_currency
from stonks.insights.returns import Flow
from stonks.store.state import SqliteState


@dataclass(frozen=True)
class RecordedFlow:
    day: date
    kind: str  # deposit | withdrawal
    amount: float  # positive
    source: str  # manual | broker | plan (made by a plan, REQ-LEAD-CASH-2)
    note: str | None = None
    id: int | None = None
    #: The currency the amount is in (the account currency when unknown).
    currency: str = "USD"
    #: The currency of the account the flow landed in.
    account_currency: str = "USD"
    #: The recorded flow this one takes back, and the one that took this
    #: one back (REQ-BOOKS-CF-7).
    reverses_id: int | None = None
    reversed_by: int | None = None
    #: What was paid when it was in another currency, and the stored rate
    #: that turned it into ``amount`` (a recorded flow only).
    original_amount: float | None = None
    original_currency: str | None = None
    fx_rate: float | None = None

    @property
    def signed(self) -> float:
        return self.amount if self.kind == "deposit" else -self.amount


#: ``created_by`` of a flow a plan made: ``plan:<plan id>``.
PLAN_ACTOR_PREFIX = "plan:"


def plan_actor(plan_id: str) -> str:
    """The ``created_by`` of the deposits plan ``plan_id`` makes."""
    return f"{PLAN_ACTOR_PREFIX}{plan_id}"


def flow_source(created_by: str | None) -> str:
    """``plan`` for a flow a plan made, else ``manual``."""
    return "plan" if (created_by or "").startswith(PLAN_ACTOR_PREFIX) else "manual"


def _has_table(state: SqliteState, name: str) -> bool:
    return bool(state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [name]))


def recorded_flows(state: SqliteState, portfolio_id: str) -> list[RecordedFlow]:
    """Every deposit and withdrawal of ``portfolio_id``, oldest first."""
    out: list[RecordedFlow] = []
    # A pre-accounts state (no portfolios table yet) has no base currency.
    found = (
        state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [portfolio_id])
        if _has_table(state, "portfolios")
        else []
    )
    base = _code(found[0]["base_currency"] if found else None, "USD")
    if _has_table(state, "portfolio_cash_flows"):
        for r in state.sql(
            "SELECT c.id, c.flow_date, c.kind, c.amount, c.note, c.original_amount,"
            " c.original_currency, c.fx_rate, c.reverses_id, r.id AS reversed_by,"
            " c.created_by"
            " FROM portfolio_cash_flows c"
            " LEFT JOIN portfolio_cash_flows r ON r.reverses_id = c.id"
            " WHERE c.portfolio_id = ? ORDER BY c.flow_date, c.id",
            [portfolio_id],
        ):
            out.append(
                RecordedFlow(
                    day=date.fromisoformat(r["flow_date"]),
                    kind=r["kind"],
                    amount=float(r["amount"]),
                    source=flow_source(r["created_by"]),
                    note=r["note"],
                    id=int(r["id"]),
                    currency=base,
                    account_currency=base,
                    reverses_id=r["reverses_id"],
                    reversed_by=r["reversed_by"],
                    original_amount=r["original_amount"],
                    original_currency=r["original_currency"],
                    fx_rate=r["fx_rate"],
                )
            )
    if _has_table(state, "broker_activities"):
        from stonks.connections.activity_match import matched_import_ids

        # an imported row a sync also brought counts once (REQ-BOOKS-IMP-12)
        doubled = matched_import_ids(state, portfolio_id)
        for r in state.sql(
            "SELECT a.id, a.trade_date, a.kind, a.amount, a.description, a.currency,"
            " acct.currency AS account_currency FROM broker_activities a"
            " LEFT JOIN broker_accounts acct ON acct.connection_id = a.connection_id"
            " AND acct.external_account_id = a.external_account_id"
            " WHERE a.portfolio_id = ? AND a.kind IN ('deposit', 'withdrawal')"
            " AND a.amount IS NOT NULL AND a.trade_date IS NOT NULL"
            " ORDER BY a.trade_date, a.id",
            [portfolio_id],
        ):
            amount = abs(float(r["amount"]))
            if amount <= 0 or int(r["id"]) in doubled:
                continue
            account = _code(r["account_currency"], base)
            out.append(
                RecordedFlow(
                    day=date.fromisoformat(str(r["trade_date"])[:10]),
                    kind=r["kind"],
                    amount=amount,
                    source="broker",
                    note=r["description"],
                    currency=_code(r["currency"], account),
                    account_currency=account,
                )
            )
    return sorted(out, key=lambda f: (f.day, f.source))


def _code(raw: object, default: str) -> str:
    text = str(raw).strip() if raw is not None else ""
    return text.upper() if text and text != "GBp" else (text or default)


FxLoader = Callable[[Iterable[str]], FxRates]


def _same(a: str, b: str) -> bool:
    return normalize_currency(a) == normalize_currency(b)


def external_flows(
    state: SqliteState, portfolio_id: str, *, fx_loader: FxLoader | None = None
) -> list[Flow]:
    """The flows as signed amounts in the account currency, for the return
    math. ``fx_loader`` is asked for rates (with the currencies involved)
    only when a flow is in another currency. A flow with no rate raises
    :class:`FxRateMissing`: a guessed flow would bend TWR and MWR. Cash that
    went up at a synced broker with no listed reason comes along as a flow
    that is not ``confirmed`` (REQ-LEAD-CASH-5)."""
    from stonks.insights.unconfirmed import unconfirmed_inflows

    out: list[Flow] = []
    for recorded, flow in _converted(recorded_flows(state, portfolio_id), fx_loader):
        if flow is None:
            raise FxRateMissing(recorded.currency, recorded.account_currency, recorded.day)
        out.append(flow)
    out += [
        Flow(m.day, m.amount, confirmed=False)
        for m in unconfirmed_inflows(state, portfolio_id, fx_loader=fx_loader)
    ]
    return sorted(out, key=lambda flow: flow.day)


def flows_between(
    state: SqliteState,
    portfolio_id: str,
    after: date,
    through: date,
    *,
    fx_loader: FxLoader | None = None,
) -> tuple[list[Flow], list[str]]:
    """The flows with ``after < day <= through`` that can be converted, and
    the currencies of those that cannot. A flow outside those days plays no
    part, whatever its currency."""
    recorded = [f for f in recorded_flows(state, portfolio_id) if after < f.day <= through]
    flows: list[Flow] = []
    missing: set[str] = set()
    for f, flow in _converted(recorded, fx_loader):
        if flow is None:
            missing.add(f.currency)
        else:
            flows.append(flow)
    return flows, sorted(missing)


def _converted(
    recorded: list[RecordedFlow], fx_loader: FxLoader | None
) -> Iterator[tuple[RecordedFlow, Flow | None]]:
    """Each flow in its account's currency, ``None`` where no rate gives it."""
    foreign = [f for f in recorded if not _same(f.currency, f.account_currency)]
    fx: FxRates | None = None
    if foreign:
        codes = {f.currency for f in foreign} | {f.account_currency for f in foreign}
        fx = fx_loader(sorted(codes)) if fx_loader is not None else FxRates([])
    for f in recorded:
        amount: float | None = f.signed
        if fx is not None and not _same(f.currency, f.account_currency):
            amount = fx.convert(f.signed, f.currency, f.account_currency, f.day)
        yield f, None if amount is None else Flow(f.day, amount)


def lake_fx_loader(open_lake: Callable[[], AbstractContextManager[Any]]) -> FxLoader:
    """An ``fx_loader`` that reads the lake's ``fx_rates`` on demand."""

    def load(codes: Iterable[str]) -> FxRates:
        from stonks.fx import load_fx_rates

        with open_lake() as lake:
            return load_fx_rates(lake, codes)

    return load


def flows_or_missing(
    state: SqliteState, portfolio_id: str, *, fx_loader: FxLoader | None = None
) -> tuple[list[Flow] | None, str | None]:
    """``(flows, None)``, or ``(None, currency)`` when a flow's currency has
    no rate. Callers then leave TWR and MWR out instead of guessing."""
    try:
        return external_flows(state, portfolio_id, fx_loader=fx_loader), None
    except FxRateMissing as exc:
        return None, exc.source
