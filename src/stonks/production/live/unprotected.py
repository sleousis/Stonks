"""Positions with no stop at the broker (REQ-EXEC-DOWN-3, REQ-EXEC-DOWN-4).

:func:`unprotected_positions` reads the ledger and names every position, or
part of one, that no confirmed working stop covers, with the reason. A stop
is confirmed when the broker acknowledged it (``accepted`` or
``partially_filled``). One that was sent and not answered protects nothing
yet. Three holders can share a ticker, each with its own line:

- ``strategy``: what Stonks bought. ``production.live.stops`` protects it.
- ``by_hand``: what the person bought here. A stop price on the ticket
  places its stop (``production.manual_stops``).
- ``outside``: what the account holds that never went through Stonks. Its
  stops, if any, cannot be seen from here.

A broker that cannot hold a stop (REQ-EXEC-DOWN-10) is the reason for every
position that asked for one: no later check places it.

:func:`alert_missing_stops` is the ``stop_watch`` job: with stops on, a
filled entry that still has no confirmed stop ``after_minutes`` after its
fill sends its owner one high alert that names the ticker. An owner who
accepted in writing that a broker holds no stops is not told again. It
reads the ledger, and the lake for stock splits, and never sends an order.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from stonks.core.corporate_actions import CorporateActions
from stonks.core.options import is_option_id
from stonks.execution.brokers.base import StopSupport
from stonks.logging import get_logger
from stonks.production.corporate_actions import ActionsFor
from stonks.production.halts import active_halts
from stonks.production.live.settings import StopAlertSettings
from stonks.production.live.stop_choice import stop_risk_acceptance, stop_settings_for
from stonks.production.live.stops import (
    LedgerFill,
    SettingsFor,
    holdings_from_fills,
    load_ledger_fills,
    placed_day,
    stops_recorded,
)
from stonks.production.ownership import manual_positions, owned_positions, traded_tickers
from stonks.production.share_basis import ShareBasis, share_basis
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.live.unprotected")

Holder = Literal["strategy", "by_hand", "outside"]
#: Why a position has no confirmed stop:
#: ``stops_off`` protective stops are off for it; ``no_stop_asked`` bought by
#: hand with no stop price; ``broker_cannot`` the broker cannot hold a stop
#: (``detail`` says why); ``not_placed`` the next check places it;
#: ``unconfirmed`` sent, the broker did not confirm it; ``refused`` the
#: broker refused it; ``ended`` it was cancelled or expired; ``partial`` a
#: stop covers only part; ``paused`` a halt holds new orders, stops too;
#: ``option`` Stonks places no stops on options; ``outside`` not held
#: through Stonks.
StopGapReason = Literal[
    "stops_off",
    "no_stop_asked",
    "broker_cannot",
    "not_placed",
    "unconfirmed",
    "refused",
    "ended",
    "partial",
    "paused",
    "option",
    "outside",
]
#: The order states in which the broker confirmed the stop works.
CONFIRMED = frozenset({"accepted", "partially_filled"})
_UNCONFIRMED = frozenset({"pending", "submitted", "unknown", "pending_cancel"})
_ENDED = frozenset({"cancelled", "expired"})
_EPS = 1e-9

Publish = Callable[[Any], Any]
#: What the broker of a portfolio says about holding a stop.
SupportFor = Callable[[str], StopSupport | None]


@dataclass(frozen=True)
class UnprotectedPosition:
    ticker: str
    holder: Holder
    #: The holder's whole position, signed (a short is negative).
    quantity: float
    #: How much of it a confirmed stop covers (always positive).
    covered: float
    reason: StopGapReason
    #: The broker's words for a refused stop, or why it cannot hold one.
    detail: str | None = None
    #: The order that opened or last grew the position (``None``: outside).
    entry_client_id: str | None = None
    #: The same entry's newest stop that worked and then ended.
    ended_stop_id: str | None = None
    #: Since when the entry has no stop: its first fill, or the moment its
    #: last working stop ended (``None``: outside).
    since: datetime | None = None
    #: Protective stops are on for this position.
    stops_on: bool = False

    @property
    def uncovered(self) -> float:
        """The quantity with no confirmed stop (always positive)."""
        return max(abs(self.quantity) - self.covered, 0.0)


@dataclass(frozen=True)
class _Stop:
    client_id: str
    side: str
    open_quantity: float
    state: str
    entry: str | None
    reason: str | None
    changed_at: datetime


def unprotected_positions(
    state: SqliteState,
    portfolio_id: str,
    *,
    settings_for: SettingsFor,
    on: date,
    outside: Mapping[str, float] | None = None,
    actions: CorporateActions | None,
    support: StopSupport | None = None,
) -> list[UnprotectedPosition]:
    """Every position of the portfolio no confirmed stop covers in full, by
    ticker. ``outside``: what its account holds that Stonks' ledger does not
    explain. ``on``: the day the halts are read for and whose shares
    everything is counted in. ``actions``: the lake's splits, ``None`` when it
    could not be read. ``support``: whether its broker can hold a stop
    (``None``: not known, so a stop may come)."""
    basis = share_basis(state, portfolio_id, actions, on=on)
    owner = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [portfolio_id])
    paused = any(
        h.halt == "all"
        for h in active_halts(
            state, on, portfolio_id=portfolio_id, user_id=owner[0]["owner_id"] if owner else None
        )
    )
    out: list[UnprotectedPosition] = []
    for by_hand, positions in (
        (False, owned_positions(state, portfolio_id, actions, on=on)),
        (True, manual_positions(state, portfolio_id, actions, on=on)),
    ):
        fills = load_ledger_fills(state, portfolio_id, actions, on=on, by_hand=by_hand)
        stops = _stops(state, portfolio_id, basis, fills, by_hand=by_hand)
        holdings = holdings_from_fills(fills, positions)
        asked = _stop_prices(state, (f.client_id for f in fills)) if by_hand else set()
        asked_tickers = {f.ticker for f in fills if f.client_id in asked}
        for ticker, quantity in sorted(positions.items()):
            holding = holdings.get(ticker)
            entry = holding.entry_client_id if holding is not None else None
            closing = "sell" if quantity > 0 else "buy"
            mine = [s for s in stops.get(ticker, []) if s.side == closing]
            covered = min(sum(s.open_quantity for s in mine if s.state in CONFIRMED), abs(quantity))
            if covered >= abs(quantity) - _EPS * max(1.0, abs(quantity)):
                continue
            on_here = settings_for(holding.strategy_id if holding and not by_hand else None).enabled
            # a person's entries each keep their own stop: the newest of any
            own = mine if by_hand else [s for s in mine if s.entry == entry]
            ended = [s for s in own if s.state in _ENDED]
            reason, detail = _why(
                ticker,
                covered=covered,
                wanted=ticker in asked_tickers if by_hand else on_here,
                by_hand=by_hand,
                paused=paused,
                newest=own[-1] if own else None,
                cannot=None if support is None else support.sentence,
            )
            first = _first_fill(state, entry)
            since = max((s.changed_at for s in ended), default=first)
            out.append(
                UnprotectedPosition(
                    ticker=ticker,
                    holder="by_hand" if by_hand else "strategy",
                    quantity=quantity,
                    covered=covered,
                    reason=reason,
                    detail=detail,
                    entry_client_id=entry,
                    ended_stop_id=ended[-1].client_id if ended else None,
                    since=since,
                    # a person who cancelled their own stop meant to
                    stops_on=on_here or (ticker in asked_tickers and not ended),
                )
            )
    for ticker, quantity in sorted((outside or {}).items()):
        if abs(quantity) > _EPS:
            out.append(UnprotectedPosition(ticker, "outside", quantity, 0.0, "outside"))
    return sorted(out, key=lambda p: (p.ticker, p.holder))


def _why(
    ticker: str,
    *,
    covered: float,
    wanted: bool,
    by_hand: bool,
    paused: bool,
    newest: _Stop | None,
    cannot: str | None,
) -> tuple[StopGapReason, str | None]:
    if is_option_id(ticker):
        return "option", None
    if covered > _EPS:
        return "partial", None
    if not wanted:
        return ("no_stop_asked" if by_hand else "stops_off"), None
    if cannot is not None:
        return "broker_cannot", cannot
    if newest is not None and newest.state in _UNCONFIRMED:
        return "unconfirmed", None
    if paused:
        return "paused", None
    if newest is not None and newest.state == "rejected":
        return "refused", newest.reason
    if newest is not None and newest.state in _ENDED:
        return "ended", None
    return "not_placed", None


def _stops(
    state: SqliteState,
    portfolio_id: str,
    basis: ShareBasis,
    fills: Iterable[LedgerFill],
    *,
    by_hand: bool,
) -> dict[str, list[_Stop]]:
    """The protective stops of the book (or the person's own) per ticker,
    oldest first, in the shares of ``basis``, as ``fills`` are."""
    if not stops_recorded(state):
        return {}
    rows = state.sql(
        "SELECT o.client_id, o.ticker, o.side, o.quantity, o.state, o.status, o.status_reason,"
        " o.decided_at, o.created_at, o.updated_at, o.decision_context_json"
        " FROM orders o WHERE o.portfolio_id = ? AND o.protective = 1"
        f" AND o.origin {'=' if by_hand else '<>'} 'manual' ORDER BY o.created_at, o.rowid",
        [portfolio_id],
    )
    filled: dict[str, float] = {}
    for f in fills:
        filled[f.client_id] = filled.get(f.client_id, 0.0) + f.quantity
    out: dict[str, list[_Stop]] = {}
    for r in rows:
        quantity = float(r["quantity"]) * basis.order_factor(
            r["ticker"], placed_day(r), status=r["status"], updated_at=r["updated_at"]
        )
        out.setdefault(r["ticker"], []).append(
            _Stop(
                client_id=r["client_id"],
                side=r["side"],
                open_quantity=max(quantity - filled.get(r["client_id"], 0.0), 0.0),
                state=r["state"] or r["status"],
                entry=_context(r["decision_context_json"]).get("entry_client_id"),
                reason=r["status_reason"],
                changed_at=_moment(r["updated_at"]),
            )
        )
    return out


def _stop_prices(state: SqliteState, client_ids: Iterable[str]) -> set[str]:
    """Of ``client_ids``, the entries whose ticket carries a stop price."""
    wanted = sorted(set(client_ids))
    if not wanted:
        return set()
    marks = ",".join("?" for _ in wanted)
    rows = state.sql(
        f"SELECT client_id, decision_context_json FROM orders WHERE client_id IN ({marks})", wanted
    )
    return {r["client_id"] for r in rows if _context(r["decision_context_json"]).get("stop_price")}


def _first_fill(state: SqliteState, client_id: str | None) -> datetime | None:
    if client_id is None:
        return None
    raw = state.sql(
        "SELECT MIN(filled_at) AS at FROM fills WHERE order_client_id = ?", [client_id]
    )[0]["at"]
    return _moment(raw) if raw else None


def _moment(raw: object) -> datetime:
    at = datetime.fromisoformat(str(raw))
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def _context(raw: object) -> dict[str, Any]:
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


# ---- the alert ------------------------------------------------------------------------


@dataclass(frozen=True)
class StopWatch:
    """What one run of the ``stop_watch`` job found."""

    #: Real-money portfolios read.
    portfolios: int = 0
    #: Entries past the limit with no confirmed stop.
    late: tuple[UnprotectedPosition, ...] = ()
    #: Portfolios that could not be read.
    failed: tuple[str, ...] = ()


def late_entries(
    positions: Iterable[UnprotectedPosition], now: datetime, settings: StopAlertSettings
) -> list[UnprotectedPosition]:
    """The positions with stops on whose entry filled ``after_minutes`` or
    more ago and has no confirmed stop for all of it."""
    limit = timedelta(minutes=settings.after_minutes)
    return [
        p
        for p in positions
        if p.stops_on and p.reason != "option" and p.since is not None and now - p.since >= limit
    ]


def alert_missing_stops(
    state: SqliteState,
    risk: Any,
    portfolio_ids: Iterable[str],
    *,
    now: datetime,
    actions_for: ActionsFor,
    settings: StopAlertSettings | None = None,
    publish: Publish | None = None,
    support_for: SupportFor | None = None,
) -> StopWatch:
    """Tell the owner of each late entry, once per entry and once more when
    a later stop of it ended too. ``actions_for`` reads the splits, so a stop
    in the shares from before one does not count as whole. ``support_for``
    says whether a portfolio's broker can hold a stop: where it cannot and the
    owner accepted that in writing, there is nothing new to tell. One portfolio's
    failure never stops the others."""
    settings = settings or StopAlertSettings()
    if not settings.enabled:
        return StopWatch()
    late: list[UnprotectedPosition] = []
    failed: list[str] = []
    count = 0
    for portfolio_id in portfolio_ids:
        count += 1
        try:
            support = support_for(portfolio_id) if support_for is not None else None
            told = support is not None and not support.holds
            if told and stop_risk_acceptance(state, portfolio_id) is not None:
                continue
            found = late_entries(
                unprotected_positions(
                    state,
                    portfolio_id,
                    settings_for=stop_settings_for(state, risk, portfolio_id),
                    on=now.date(),
                    actions=actions_for(traded_tickers(state, [portfolio_id])),
                    support=support,
                ),
                now,
                settings,
            )
        except Exception as exc:
            _log.error("stop_watch.failed", portfolio_id=portfolio_id, error=str(exc))
            failed.append(portfolio_id)
            continue
        for position in found:
            _alert(state, portfolio_id, position, settings, publish)
        late.extend(found)
    return StopWatch(portfolios=count, late=tuple(late), failed=tuple(failed))


def _alert(
    state: SqliteState,
    portfolio_id: str,
    p: UnprotectedPosition,
    settings: StopAlertSettings,
    publish: Publish | None,
) -> None:
    from stonks.notify.events import Audience, Event, batch_key
    from stonks.production.live.alerts import portfolio_name, send_alerts

    _log.warning("stop_watch.late", portfolio_id=portfolio_id, ticker=p.ticker, reason=p.reason)
    part = "Part of " if p.covered > _EPS else ""
    why = f"{p.detail}." if p.reason == "broker_cannot" else "Open Portfolios to see why."
    event = Event(
        category="risk",
        level="warning",
        urgency="high",
        title="A position has no stop",
        body=(
            f"{part}{p.ticker} in {portfolio_name(state, portfolio_id)} has had no confirmed stop"
            f" at the broker for {settings.after_minutes} minutes or more. {why}"
        ),
        audience=Audience.owner_of(portfolio_id),
        dedupe_key=(
            "stop_missing:"
            + batch_key([f"{portfolio_id}|{p.entry_client_id}|{p.ended_stop_id or ''}"])
        ),
        deep_link="/portfolios",
        portfolio_id=portfolio_id,
        live=True,
    )
    send_alerts(state, publish, [event])
