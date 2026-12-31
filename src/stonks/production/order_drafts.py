"""Order drafts (roadmap 20.4 safety): an order proposed, not placed.

The assistant never places an order. It may only create a draft, which a
person approves in the web app with a fresh second factor. Only then the
draft becomes a manual order and goes through every check
(:mod:`stonks.production.manual`). Deterministic code decides, the model
only proposes:

- the ticker must be an instrument the lake knows, with a recent close;
- the server computes the reference price (the latest close) and the
  notional, never the caller;
- a limit price must sit inside the price band around the reference;
- an :class:`Envelope` limits what a source may draft: an optional ticker
  allowlist, a notional cap per order and per day (in the envelope's cap
  currency: a draft in another currency is converted at the latest stored
  FX rate first, CHAT-SAFE-23), and how long a draft stays approvable;
- the same retry key returns the draft already made, so a retried write
  never makes two;
- Stop trading (the kill switch) holds the pending drafts it covers: they
  cannot be approved and do not expire while it is on, and on resume they
  get back the time they had left (:func:`holding_halts`,
  :func:`release_held_drafts`, REQ-UX-SAFE-4).

Any failed check raises :class:`DraftRefused`: nothing is created.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from stonks.fx.rates import load_fx_rates
from stonks.fx.units import instrument_currencies
from stonks.logging import get_logger
from stonks.production.prices import load_prices
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.production.halts import Halt

_log = get_logger("stonks.production.order_drafts")

DraftSource = Literal["assistant", "console", "mcp"]
DraftStatus = Literal["pending", "placed", "rejected", "expired", "cancelled"]
OPEN_STATUSES = ("pending",)


class DraftRefused(ValueError):
    """The draft was not created (or cannot change state)."""


class DraftNotFound(LookupError):
    """No such draft for this person."""


@dataclass(frozen=True)
class Envelope:
    """What one source may draft. ``None`` caps are unlimited."""

    allowed_tickers: frozenset[str] | None = None
    max_order_notional: float | None = None
    max_day_notional: float | None = None
    #: Largest distance of a limit price from the reference, as a fraction.
    price_band: float = 0.05
    ttl: timedelta = timedelta(hours=24)
    max_price_staleness_days: int = 5
    #: The currency the notional caps are in (CHAT-SAFE-23). A draft quoted
    #: in another currency is converted at the latest stored FX rate before
    #: the caps are checked. None: the caps take the draft's own amount.
    cap_currency: str | None = None


@dataclass(frozen=True)
class DraftRequest:
    owner_id: str
    portfolio_id: str
    source: DraftSource
    retry_key: str
    ticker: str
    side: Literal["buy", "sell"]
    quantity: float
    reason: str
    order_type: Literal["market", "limit"] = "market"
    limit_price: float | None = None
    conversation_id: str | None = None


@dataclass(frozen=True)
class Draft:
    id: str
    owner_id: str
    portfolio_id: str
    source: str
    conversation_id: str | None
    retry_key: str
    ticker: str
    side: str
    quantity: float
    order_type: str
    limit_price: float | None
    reason: str
    reference_price: float
    notional: float
    status: str
    client_id: str | None
    created_at: str
    expires_at: str
    decided_at: str | None
    decided_by: str | None
    decision_note: str | None

    @classmethod
    def from_row(cls, row: Any) -> Draft:
        return cls(**{k: row[k] for k in cls.__dataclass_fields__})


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def create_draft(
    state: SqliteState,
    lake: DuckDBLake,
    request: DraftRequest,
    envelope: Envelope,
    *,
    now: datetime | None = None,
) -> tuple[Draft, bool]:
    """``(draft, created)``: the new draft, or the one this retry key made
    before (``created`` False). A key already used for a different order is
    refused, never answered with the old draft. Raises :class:`DraftRefused`."""
    now = now or datetime.now(UTC)
    existing = state.sql(
        "SELECT * FROM order_drafts WHERE owner_id = ? AND retry_key = ?",
        [request.owner_id, request.retry_key],
    )
    ticker = request.ticker.strip().upper()
    if existing:
        draft = Draft.from_row(existing[0])
        if (
            draft.portfolio_id,
            draft.ticker,
            draft.side,
            draft.quantity,
            draft.order_type,
            draft.limit_price,
        ) != (
            request.portfolio_id,
            ticker,
            request.side,
            float(request.quantity),
            request.order_type,
            request.limit_price,
        ):
            raise DraftRefused(
                "this retry key was already used for a different order: use a new one"
            )
        return draft, False
    if request.quantity <= 0:
        raise DraftRefused("the quantity must be positive")
    if len(request.reason.strip()) < 3:
        raise DraftRefused("say why (a reason of at least 3 characters)")
    if envelope.allowed_tickers is not None and ticker not in envelope.allowed_tickers:
        raise DraftRefused(f"{ticker} is not on the allowed list for drafts")
    known = lake.sql("SELECT 1 FROM instruments WHERE id = ? LIMIT 1", [ticker])
    priced = load_prices(
        lake, [ticker], [], now.date(), max_staleness_days=envelope.max_price_staleness_days
    )
    reference = priced.prices.get(ticker)
    if reference is None or ticker not in priced.fresh or reference <= 0:
        raise DraftRefused(f"no recent close for {ticker}: resolve the ticker first")
    if known.empty:
        raise DraftRefused(f"{ticker} is not a known instrument")
    if request.order_type == "limit":
        if request.limit_price is None or request.limit_price <= 0:
            raise DraftRefused("a limit order needs a positive limit price")
        distance = abs(request.limit_price / reference - 1.0)
        if distance > envelope.price_band:
            raise DraftRefused(
                f"limit {request.limit_price:g} is {distance:.1%} from the latest close "
                f"{reference:g}, outside the {envelope.price_band:.0%} band"
            )
    elif request.limit_price is not None:
        raise DraftRefused("a market order takes no limit price")
    notional = float(request.quantity) * float(reference)
    capped = _in_cap_currency(lake, ticker, notional, envelope, now)
    checked = capped.amount if capped is not None else notional
    unit = f" {envelope.cap_currency}" if capped is not None else ""
    if envelope.max_order_notional is not None and checked > envelope.max_order_notional:
        raise DraftRefused(
            f"notional {checked:,.2f}{unit} is above the per-order cap "
            f"{envelope.max_order_notional:,.2f}{unit}"
        )
    if envelope.max_day_notional is not None:
        used = _day_notional(state, request.owner_id, request.source, now)
        if used + checked > envelope.max_day_notional:
            raise DraftRefused(
                f"today's drafts would reach {used + checked:,.2f}{unit}, above the daily cap "
                f"{envelope.max_day_notional:,.2f}{unit}"
            )
    draft_id = f"od_{secrets.token_hex(8)}"
    state.execute(
        "INSERT INTO order_drafts (id, owner_id, portfolio_id, source, conversation_id,"
        " retry_key, ticker, side, quantity, order_type, limit_price, reason, reference_price,"
        " notional, status, created_at, expires_at, instrument_currency, cap_currency,"
        " cap_notional)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)",
        [
            draft_id,
            request.owner_id,
            request.portfolio_id,
            request.source,
            request.conversation_id,
            request.retry_key,
            ticker,
            request.side,
            float(request.quantity),
            request.order_type,
            request.limit_price,
            request.reason.strip(),
            float(reference),
            notional,
            _iso(now),
            _iso(now + envelope.ttl),
            capped.currency if capped is not None else None,
            envelope.cap_currency.upper() if capped is not None and envelope.cap_currency else None,
            capped.amount if capped is not None else None,
        ],
    )
    _log.info(
        "order_draft.created",
        draft_id=draft_id,
        source=request.source,
        ticker=ticker,
        notional=round(notional, 2),
    )
    return get_draft(state, request.owner_id, draft_id), True


@dataclass(frozen=True)
class _Capped:
    """A draft's notional in the cap currency (CHAT-SAFE-23)."""

    currency: str
    amount: float


def _in_cap_currency(
    lake: DuckDBLake, ticker: str, notional: float, envelope: Envelope, now: datetime
) -> _Capped | None:
    """The notional in the envelope's cap currency, or None when the
    envelope has no caps or no cap currency, or the instrument's currency is
    not stored. Raises :class:`DraftRefused` when no dated rate converts it,
    since the caps cannot be checked then."""
    cap = envelope.cap_currency
    if cap is None or (envelope.max_order_notional is None and envelope.max_day_notional is None):
        return None
    currency = instrument_currencies(lake, [ticker]).get(ticker)
    if currency is None:
        return None
    cap = cap.upper()
    if currency == cap:
        return _Capped(currency, notional)
    rates = load_fx_rates(lake, [currency, cap], end=now.date())
    rate = rates.rate(currency, cap, now.date())
    day = rates.rate_day(currency, cap, now.date())
    if rate is None or day is None:
        raise DraftRefused(
            f"no FX rate from {currency} to {cap} is stored, so the {cap} caps cannot be "
            "checked: load FX rates first"
        )
    return _Capped(currency, notional * rate)


def record_currencies(
    state: SqliteState, lake: Any, draft: Draft, *, cap_currency: str | None = None
) -> None:
    """Store the instrument's currency, the portfolio's base currency and,
    when they differ, the notional converted at the latest stored FX rate
    with that rate's date (CHAT-GENUI-24). An unknown currency or a missing
    rate leaves the conversion empty; the draft itself stands."""
    rows = state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [draft.portfolio_id])
    base = (rows[0]["base_currency"] or "").upper() if rows else ""
    instrument = instrument_currencies(lake, [draft.ticker]).get(draft.ticker) or base
    rate = rate_day = converted = None
    if instrument and base and instrument != base:
        day = datetime.fromisoformat(draft.created_at).date()
        fx = load_fx_rates(lake, [instrument, base], end=day)
        rate = fx.rate(instrument, base, day)
        found = fx.rate_day(instrument, base, day)
        if rate is not None:
            converted = float(draft.notional) * rate
            rate_day = found.isoformat() if found else None
    state.execute(
        "UPDATE order_drafts SET instrument_currency = ?, base_currency = ?, cap_currency = ?,"
        " fx_rate = ?, fx_rate_date = ?, converted_notional = ? WHERE id = ?",
        [instrument or None, base or None, cap_currency, rate, rate_day, converted, draft.id],
    )


def _day_notional(state: SqliteState, owner_id: str, source: str, now: datetime) -> float:
    rows = state.sql(
        "SELECT COALESCE(SUM(COALESCE(cap_notional, notional)), 0) AS n"
        " FROM order_drafts WHERE owner_id = ?"
        " AND source = ? AND substr(created_at, 1, 10) = ? AND status IN ('pending', 'placed')",
        [owner_id, source, now.date().isoformat()],
    )
    return float(rows[0]["n"])


def get_draft(state: SqliteState, owner_id: str, draft_id: str) -> Draft:
    rows = state.sql(
        "SELECT * FROM order_drafts WHERE id = ? AND owner_id = ?", [draft_id, owner_id]
    )
    if not rows:
        raise DraftNotFound(f"no order draft {draft_id!r}")
    return Draft.from_row(rows[0])


def list_drafts(
    state: SqliteState,
    owner_id: str,
    *,
    status: str | None = None,
    now: datetime | None = None,
) -> list[Draft]:
    """A person's drafts, newest first (expired ones are marked first)."""
    expire_drafts(state, now=now)
    where, params = "owner_id = ?", [owner_id]
    if status is not None:
        where += " AND status = ?"
        params.append(status)
    rows = state.sql(
        f"SELECT * FROM order_drafts WHERE {where} ORDER BY created_at DESC, id DESC", params
    )
    return [Draft.from_row(r) for r in rows]


def holding_halts(
    state: SqliteState, portfolio_ids: Iterable[str], *, now: datetime | None = None
) -> dict[str, int]:
    """The Stop trading (kill switch) halt holding each portfolio's drafts:
    ``{portfolio_id: halt_id}`` for those a kill covers now (globally, its
    owner's, or its own). Other halts hold nothing here."""
    from stonks.production.halts import active_halts

    day = (now or datetime.now(UTC)).date()
    held: dict[str, int] = {}
    for pid in dict.fromkeys(portfolio_ids):
        rows = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [pid])
        owner = rows[0]["owner_id"] if rows else None
        kills = [
            h for h in active_halts(state, day, portfolio_id=pid, user_id=owner) if h.kind == "kill"
        ]
        if kills:
            held[pid] = kills[0].id
    return held


def expire_drafts(state: SqliteState, *, now: datetime | None = None) -> int:
    """Mark pending drafts past their expiry, except those Stop trading holds."""
    now = now or datetime.now(UTC)
    rows = state.sql(
        "SELECT id, portfolio_id FROM order_drafts WHERE status = 'pending' AND expires_at <= ?",
        [_iso(now)],
    )
    if not rows:
        return 0
    held = holding_halts(state, (r["portfolio_id"] for r in rows), now=now)
    ids = [r["id"] for r in rows if r["portfolio_id"] not in held]
    if not ids:
        return 0
    cur = state.execute(
        "UPDATE order_drafts SET status = 'expired', decided_at = ?, decision_note = 'expired'"
        f" WHERE status = 'pending' AND id IN ({','.join('?' for _ in ids)})",
        [_iso(now), *ids],
    )
    return int(cur.rowcount or 0)


def claim_draft(
    state: SqliteState,
    owner_id: str,
    draft_id: str,
    status: DraftStatus,
    *,
    actor: str,
    note: str | None = None,
    now: datetime | None = None,
) -> Draft:
    """Move a pending draft to ``status`` once (a second call is refused)."""
    now = now or datetime.now(UTC)
    expire_drafts(state, now=now)
    draft = get_draft(state, owner_id, draft_id)
    if status == "placed" and draft.status == "pending":
        halt_id = holding_halts(state, [draft.portfolio_id], now=now).get(draft.portfolio_id)
        if halt_id is not None:
            raise DraftRefused(
                f"draft {draft_id} is held by Stop trading (halt {halt_id}): "
                "resume trading to approve it"
            )
    cur = state.execute(
        "UPDATE order_drafts SET status = ?, decided_at = ?, decided_by = ?, decision_note = ?"
        " WHERE id = ? AND owner_id = ? AND status = 'pending'",
        [status, _iso(now), actor, note, draft_id, owner_id],
    )
    if not cur.rowcount:
        raise DraftRefused(f"draft {draft_id} is {draft.status}, not pending")
    return get_draft(state, owner_id, draft_id)


def unclaim_draft(state: SqliteState, draft_id: str) -> None:
    """Give a draft claimed for placing back to its owner, when the order
    was refused before anything was written or sent (its large amount still
    has to be typed, another send was running). A draft that became an
    order keeps its status."""
    state.execute(
        "UPDATE order_drafts SET status = 'pending', decided_at = NULL, decided_by = NULL,"
        " decision_note = NULL WHERE id = ? AND status = 'placed' AND client_id IS NULL",
        [draft_id],
    )


def withdraw_for_conversation(
    state: SqliteState,
    owner_id: str,
    conversation_id: str,
    *,
    actor: str,
    note: str,
    now: datetime | None = None,
) -> list[str]:
    """Withdraw the open drafts one chat made, when its owner deletes the
    chat and chooses to discard them too (CHAT-GENUI-22). Placed, rejected
    and expired drafts keep their status. Returns the withdrawn ids."""
    now = now or datetime.now(UTC)
    rows = state.sql(
        "SELECT id FROM order_drafts WHERE owner_id = ? AND conversation_id = ?"
        " AND status IN ('pending', 'needs_recheck')",
        [owner_id, conversation_id],
    )
    ids = [str(r["id"]) for r in rows]
    if ids:
        state.execute(
            "UPDATE order_drafts SET status = 'withdrawn', decided_at = ?, decided_by = ?,"
            " decision_note = ? WHERE status IN ('pending', 'needs_recheck')"
            f" AND id IN ({','.join('?' for _ in ids)})",
            [_iso(now), actor, note, *ids],
        )
    return ids


def mark_placed(state: SqliteState, draft_id: str, client_id: str) -> None:
    state.execute("UPDATE order_drafts SET client_id = ? WHERE id = ?", [client_id, draft_id])


def release_held_drafts(state: SqliteState, halt: Halt, *, now: datetime | None = None) -> int:
    """After Stop trading ``halt`` was resumed: give each pending draft it
    covered the time it had left when trading stopped (counted from the later
    of its creation and the stop), unless another kill still holds it.
    Returns how many drafts got time back. Never shortens an expiry."""
    now = now or datetime.now(UTC)
    if halt.scope == "global":
        where, params = "1 = 1", []
    elif halt.scope == "user":
        where, params = "p.owner_id = ?", [halt.user_id]
    else:
        where, params = "d.portfolio_id = ?", [halt.portfolio_id]
    rows = state.sql(
        "SELECT d.id, d.portfolio_id, d.created_at, d.expires_at FROM order_drafts d"
        f" JOIN portfolios p ON p.id = d.portfolio_id WHERE d.status = 'pending' AND {where}",
        params,
    )
    still = holding_halts(state, (r["portfolio_id"] for r in rows), now=now)
    stopped = datetime.fromisoformat(halt.tripped_at)
    moved = 0
    for row in rows:
        if row["portfolio_id"] in still:
            continue
        expires = datetime.fromisoformat(row["expires_at"])
        held_from = max(stopped, datetime.fromisoformat(row["created_at"]))
        left = expires - held_from
        new = now + left
        if left.total_seconds() <= 0 or new <= expires:
            continue
        state.execute(
            "UPDATE order_drafts SET expires_at = ? WHERE id = ? AND status = 'pending'",
            [_iso(new), row["id"]],
        )
        moved += 1
    if moved:
        _log.info("order_drafts.released", halt_id=halt.id, count=moved)
    return moved


#: Why a corporate action voids a draft (CHAT-MKT-4): the card's words.
VoidReason = Literal["split", "ex_dividend", "ticker_change"]


def corporate_action(lake: DuckDBLake, ticker: str, since: date, until: date) -> VoidReason | None:
    """A split, a dividend ex-date or a ticker change of ``ticker`` that
    took effect after ``since`` and on or before ``until`` (CHAT-MKT-4).
    A draft made before it was priced on the old terms."""
    if until <= since:
        return None
    checks: tuple[tuple[VoidReason, str], ...] = (
        ("split", "SELECT 1 FROM stock_splits WHERE ticker = ? AND date > ? AND date <= ? LIMIT 1"),
        (
            "ex_dividend",
            "SELECT 1 FROM dividends WHERE ticker = ? AND ex_date > ? AND ex_date <= ? LIMIT 1",
        ),
        (
            "ticker_change",
            "SELECT 1 FROM symbol_changes WHERE old_symbol = ? AND valid_to >= ?"
            " AND valid_to <= ? LIMIT 1",
        ),
    )
    for reason, sql in checks:
        if not lake.sql(sql, [ticker, since, until]).empty:
            return reason
    from stonks.universes.symbol_changes import US_SYMBOL_CHANGES

    if any(old == ticker and since < day <= until for old, _, day in US_SYMBOL_CHANGES):
        return "ticker_change"
    return None


def void_draft(
    state: SqliteState, draft_id: str, reason: VoidReason, *, now: datetime | None = None
) -> bool:
    """Void an open draft for a corporate action. False when it was not open."""
    now = now or datetime.now(UTC)
    cur = state.execute(
        "UPDATE order_drafts SET status = 'voided', void_reason = ?, decided_at = ?,"
        " decision_note = ? WHERE id = ? AND status IN ('pending', 'needs_recheck')",
        [reason, _iso(now), f"voided: {reason.replace('_', ' ')}", draft_id],
    )
    if cur.rowcount:
        _log.info("order_draft.voided", draft_id=draft_id, reason=reason)
    return bool(cur.rowcount)


def mark_needs_recheck(state: SqliteState, draft_id: str) -> bool:
    """A pending draft needs a fresh price before anyone approves it."""
    cur = state.execute(
        "UPDATE order_drafts SET status = 'needs_recheck' WHERE id = ? AND status = 'pending'",
        [draft_id],
    )
    return bool(cur.rowcount)


def set_moments(
    state: SqliteState,
    draft_id: str,
    *,
    first_execution_at: datetime | None,
    halt_status: str,
    session_note: str | None,
) -> None:
    """The trading moments seen when the draft was made (CHAT-MKT-1, 5, 6):
    drafts trade in regular hours only, so ``extended_hours`` stays 0."""
    state.execute(
        "UPDATE order_drafts SET first_execution_at = ?, extended_hours = 0, halt_status = ?,"
        " session_note = ? WHERE id = ?",
        [
            _iso(first_execution_at) if first_execution_at is not None else None,
            halt_status,
            session_note,
            draft_id,
        ],
    )
