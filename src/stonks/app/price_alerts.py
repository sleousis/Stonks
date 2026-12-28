"""PriceAlertService: your own price alert rules (roadmap 20.2).

A rule watches one ticker, or every ticker of one of your watchlists, for a
crossing of a level, a move by a percent over a window, or a coming event:
earnings or an ex-dividend date within some days (REQ-NOTIF-EVENT-3). The
``price_alerts`` scheduler job checks every rule after the prices are
ingested (:mod:`stonks.price_alerts`) and sends the firings through the
notification router: your feed, push, email, Telegram and your webhook,
with your quiet hours and preferences.

- Every call is scoped to the caller: another person's rule reads as
  missing (404), admins included.
- Reading needs ``data.read``. Creating, changing and deleting need
  ``notifications.manage`` (like your other notification settings).
- Running the check by hand (``evaluate``) is an operator action
  (``operations.run``), used by the scheduler's API backend.
"""

from __future__ import annotations

import re
import secrets
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stonks.accounts.audit import iso_now
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.pagination import Page
from stonks.app.price_currency import quoted_currencies
from stonks.app.serialize import UtcDatetime, UtcText
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.notify.events import Event
from stonks.price_alerts import RunSummary, run_price_alerts
from stonks.price_alerts.model import EVENT_KINDS, MAX_DAYS_AHEAD, Condition, TriggerMode
from stonks.store.state import SqliteState

#: Most rules one person may keep.
MAX_RULES = 200

_TICKER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-_^=]{0,39}$")

#: The cooldown of an ``every`` rule when none is given: one firing a day.
DEFAULT_COOLDOWN_HOURS = 24


class PriceAlertView(BaseModel):
    id: str
    name: str | None
    target_kind: Literal["ticker", "watchlist"]
    ticker: str | None
    watchlist_id: str | None
    condition: Condition
    level: float | None
    #: The currency of ``level``, as the lake quotes the ticker. Null for a
    #: watchlist, whose tickers can differ, and when unknown.
    currency: str | None = None
    pct: float | None
    window_days: int | None
    #: Event conditions: how many calendar days ahead the alert looks.
    days_ahead: int | None = None
    enabled: bool
    #: ``once`` turns the alert off after it fires; ``every`` fires again
    #: after ``cooldown_hours``.
    trigger_mode: TriggerMode = "once"
    cooldown_hours: int | None = None
    #: The last day the alert is checked, or null for no end.
    expires_on: date | None = None
    #: The price and time the rule last checked, per ticker.
    last_seen: dict[str, dict[str, Any]] = Field(default_factory=dict)
    #: When the rule last fired (UTC), or None when it never has.
    last_fired_at: UtcDatetime | None = None
    #: How many times the rule has fired.
    times_fired: int = 0
    #: Alerts read daily closes, not live prices: the check runs this many
    #: minutes after the session close, or ``None`` when no such job is on.
    check_minutes_after_close: int | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class _RuleFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: float | None = Field(default=None, gt=0, description="The price to watch (crossings).")
    pct: float | None = Field(
        default=None, gt=0, le=1000, description="Percent move, either way (moves_pct)."
    )
    window_days: int | None = Field(
        default=None, ge=1, le=365, description="Calendar days the move is measured over."
    )
    days_ahead: int | None = Field(
        default=None,
        ge=1,
        le=MAX_DAYS_AHEAD,
        description="Calendar days before the event the alert may fire (earnings_within,"
        " ex_dividend_within).",
    )
    cooldown_hours: int | None = Field(
        default=None,
        ge=0,
        le=24 * 365,
        description="Hours an `every` alert waits after firing before it fires again.",
    )
    expires_on: date | None = Field(
        default=None, description="The last day the alert is checked; null for no end."
    )


class PriceAlertCreate(_RuleFields):
    """A rule on one ticker (``ticker``) or on one of your watchlists
    (``watchlist_id``), not both."""

    name: str | None = Field(default=None, max_length=80)
    ticker: str | None = None
    watchlist_id: str | None = Field(default=None, max_length=64)
    condition: Condition
    enabled: bool = True
    trigger_mode: TriggerMode = Field(
        default="once",
        description="once (the default) turns the alert off after it fires; every fires on"
        " each crossing after a cooldown.",
    )

    @field_validator("ticker")
    @classmethod
    def _ticker(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().upper()
        if not _TICKER.match(v):
            raise ValueError(f"{v!r} is not an instrument id")
        return v

    @model_validator(mode="after")
    def _shape(self) -> PriceAlertCreate:
        if (self.ticker is None) == (self.watchlist_id is None):
            raise ValueError("give a ticker or a watchlist_id, not both")
        _check_condition(self.condition, self.level, self.pct, self.window_days, self.days_ahead)
        return self


class PriceAlertUpdate(_RuleFields):
    """Change the name, the thresholds, how often it fires, its end date or
    switch the rule on or off. The target and the condition stay (make a
    new rule for another one)."""

    name: str | None = Field(default=None, max_length=80)
    enabled: bool | None = None
    trigger_mode: TriggerMode | None = None


class PriceAlertEventView(BaseModel):
    id: int
    rule_id: str
    ticker: str
    observed_at: UtcText
    #: Null for an event alert, which has no price.
    price: float | None
    #: The day an event alert named.
    event_date: date | None = None
    #: The currency of ``price``, as the lake quotes the instrument.
    currency: str | None = None
    detail: str
    created_at: UtcDatetime


class PriceAlertRunView(BaseModel):
    as_of: date
    rules: int
    checked: int
    fired: int
    published: int
    skipped_no_price: int
    cooled_down: int = 0
    expired: int = 0


def _cooldown(condition: str, trigger: str, hours: int | None) -> int | None:
    """``every`` keeps its cooldown (a day when none is given); ``once`` has
    none, and neither has an event, which does not repeat."""
    if trigger != "every" or condition in EVENT_KINDS:
        return None
    return DEFAULT_COOLDOWN_HOURS if hours is None else hours


def _check_condition(
    condition: str,
    level: float | None,
    pct: float | None,
    window_days: int | None,
    days_ahead: int | None,
) -> None:
    if condition in ("crosses_above", "crosses_below"):
        if level is None:
            raise ValueError(f"{condition} needs a level")
    elif condition in EVENT_KINDS:
        if days_ahead is None:
            raise ValueError(f"{condition} needs days_ahead")
    elif pct is None or window_days is None:
        raise ValueError("moves_pct needs pct and window_days")


def _aware(text: str) -> datetime:
    """A stored ISO time as an aware UTC datetime (old rows may lack the offset)."""
    value = datetime.fromisoformat(text)
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _view(
    row: sqlite3.Row,
    seen: dict[str, dict[str, Any]],
    fired: tuple[datetime | None, int] = (None, 0),
    *,
    check_after: int | None,
) -> PriceAlertView:
    r = dict(row)
    return PriceAlertView(
        id=r["id"],
        name=r["name"],
        target_kind=r["target_kind"],
        ticker=r["ticker"],
        watchlist_id=r["watchlist_id"],
        condition=r["condition"],
        level=r["level"],
        pct=r["pct"],
        window_days=r["window_days"],
        days_ahead=r["days_ahead"],
        enabled=bool(r["enabled"]),
        trigger_mode=r["trigger_mode"],
        cooldown_hours=r["cooldown_hours"],
        expires_on=date.fromisoformat(r["expires_on"]) if r["expires_on"] else None,
        last_seen=seen,
        last_fired_at=fired[0],
        times_fired=fired[1],
        check_minutes_after_close=check_after,
        created_at=_aware(r["created_at"]),
        updated_at=_aware(r["updated_at"]),
    )


def _priced(context: AppContext, views: list[PriceAlertView]) -> list[PriceAlertView]:
    """Each alert on one ticker with the currency of its level."""
    units = quoted_currencies(context, [v.ticker for v in views if v.ticker])
    for view in views:
        view.currency = units.get(view.ticker) if view.ticker else None
    return views


class PriceAlertService:
    def __init__(
        self,
        context: AppContext,
        *,
        publisher: Callable[[SqliteState], Callable[[Event], Any]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._ctx = context
        self._publisher = publisher
        self._clock = clock or (lambda: datetime.now(UTC))

    # ---- rules -------------------------------------------------------------------------

    def list(self, principal: Principal) -> list[PriceAlertView]:
        """Your rules, oldest first."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT * FROM price_alert_rules WHERE owner_id = ? ORDER BY created_at, id",
                [principal.user_id],
            )
            ids = [r["id"] for r in rows]
            seen = self._seen(state, ids)
            fired = self._fired(state, ids)
        after = self.check_after()
        return _priced(
            self._ctx,
            [
                _view(r, seen.get(r["id"], {}), fired.get(r["id"], (None, 0)), check_after=after)
                for r in rows
            ],
        )

    def get(self, principal: Principal, alert_id: str) -> PriceAlertView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            row = self._owned(state, principal, alert_id)
            seen = self._seen(state, [alert_id]).get(alert_id, {})
            fired = self._fired(state, [alert_id]).get(alert_id, (None, 0))
            view = _view(row, seen, fired, check_after=self.check_after())
        return _priced(self._ctx, [view])[0]

    def create(self, principal: Principal, body: PriceAlertCreate) -> PriceAlertView:
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        from stonks.quotas.service import quotas_for

        quotas_for(self._ctx).check(principal.user_id, "price_alerts_active")
        self._check_end(body.expires_on)
        now = iso_now()
        rid = f"pal_{secrets.token_hex(6)}"
        after = self.check_after()  # may read a settings file: not inside the write
        with self._ctx.state() as state, state.transaction():
            count = int(
                state.sql(
                    "SELECT COUNT(*) FROM price_alert_rules WHERE owner_id = ?",
                    [principal.user_id],
                )[0][0]
            )
            if count >= MAX_RULES:
                raise ValidationError(f"you can keep at most {MAX_RULES} price alerts")
            if body.watchlist_id is not None:
                owned = state.sql(
                    "SELECT 1 FROM watchlists WHERE id = ? AND owner_id = ?",
                    [body.watchlist_id, principal.user_id],
                )
                if not owned:
                    raise NotFoundError(f"no watchlist with id {body.watchlist_id!r}")
            state.execute(
                "INSERT INTO price_alert_rules (id, owner_id, name, target_kind, ticker,"
                " watchlist_id, condition, level, pct, window_days, enabled, created_at,"
                " updated_at, trigger_mode, cooldown_hours, expires_on, days_ahead)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    rid,
                    principal.user_id,
                    (body.name or "").strip() or None,
                    "ticker" if body.ticker else "watchlist",
                    body.ticker,
                    body.watchlist_id,
                    body.condition,
                    body.level,
                    body.pct,
                    body.window_days,
                    int(body.enabled),
                    now,
                    now,
                    body.trigger_mode,
                    _cooldown(body.condition, body.trigger_mode, body.cooldown_hours),
                    body.expires_on.isoformat() if body.expires_on else None,
                    body.days_ahead,
                ],
            )
            view = _view(self._owned(state, principal, rid), {}, check_after=after)
        return _priced(self._ctx, [view])[0]

    def update(self, principal: Principal, alert_id: str, body: PriceAlertUpdate) -> PriceAlertView:
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        after = self.check_after()
        with self._ctx.state() as state, state.transaction():
            row = dict(self._owned(state, principal, alert_id))
            fields = body.model_fields_set
            level = body.level if "level" in fields else row["level"]
            pct = body.pct if "pct" in fields else row["pct"]
            window = body.window_days if "window_days" in fields else row["window_days"]
            ahead = body.days_ahead if "days_ahead" in fields else row["days_ahead"]
            try:
                _check_condition(row["condition"], level, pct, window, ahead)
            except ValueError as exc:
                raise ValidationError(str(exc)) from None
            name = ((body.name or "").strip() or None) if "name" in fields else row["name"]
            enabled = row["enabled"] if body.enabled is None else int(body.enabled)
            trigger = body.trigger_mode or row["trigger_mode"]
            hours = body.cooldown_hours if "cooldown_hours" in fields else row["cooldown_hours"]
            if "expires_on" in fields:
                self._check_end(body.expires_on)
                ends = body.expires_on.isoformat() if body.expires_on else None
            else:
                ends = row["expires_on"]
            state.execute(
                "UPDATE price_alert_rules SET name = ?, level = ?, pct = ?, window_days = ?,"
                " enabled = ?, trigger_mode = ?, cooldown_hours = ?, expires_on = ?,"
                " days_ahead = ?, updated_at = ? WHERE id = ?",
                [
                    name,
                    level,
                    pct,
                    window,
                    enabled,
                    trigger,
                    _cooldown(row["condition"], trigger, hours),
                    ends,
                    ahead,
                    iso_now(),
                    alert_id,
                ],
            )
            if any(f in fields for f in ("level", "pct", "window_days")):
                # New thresholds start from the next price, not an old one.
                state.execute("DELETE FROM price_alert_state WHERE rule_id = ?", [alert_id])
            seen = self._seen(state, [alert_id]).get(alert_id, {})
            fired = self._fired(state, [alert_id]).get(alert_id, (None, 0))
            row = self._owned(state, principal, alert_id)
            view = _view(row, seen, fired, check_after=after)
        return _priced(self._ctx, [view])[0]

    def delete(self, principal: Principal, alert_id: str) -> None:
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        with self._ctx.state() as state, state.transaction():
            self._owned(state, principal, alert_id)
            state.execute("DELETE FROM price_alert_rules WHERE id = ?", [alert_id])

    def events(
        self, principal: Principal, *, rule_id: str | None, limit: int, offset: int
    ) -> Page[PriceAlertEventView]:
        """When your rules fired, newest first."""
        require(principal, Permission.READ)
        where = "owner_id = ?"
        params: list[Any] = [principal.user_id]
        if rule_id is not None:
            where += " AND rule_id = ?"
            params.append(rule_id)
        with self._ctx.state() as state:
            total = int(
                state.sql(f"SELECT COUNT(*) FROM price_alert_events WHERE {where}", params)[0][0]
            )
            rows = state.sql(
                f"SELECT * FROM price_alert_events WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
        items = [
            PriceAlertEventView(
                id=r["id"],
                rule_id=r["rule_id"],
                ticker=r["ticker"],
                observed_at=r["observed_at"],
                price=float(r["price"]) if r["price"] is not None else None,
                event_date=date.fromisoformat(r["event_date"]) if r["event_date"] else None,
                detail=r["detail"],
                created_at=datetime.fromisoformat(r["created_at"]),
            )
            for r in rows
        ]
        units = quoted_currencies(self._ctx, [i.ticker for i in items])
        for item in items:
            item.currency = units.get(item.ticker)
        return Page[PriceAlertEventView](items=items, total=total, limit=limit, offset=offset)

    # ---- the check ---------------------------------------------------------------------

    def evaluate(self, principal: Principal | None = None, as_of: date | None = None) -> RunSummary:
        """Check every enabled rule of every person now (the scheduler job,
        or an operator). ``principal=None`` is in-process."""
        if principal is not None:
            require(principal, Permission.OPERATIONS_RUN)
        now = self._clock()
        day = as_of or now.date()
        with self._ctx.state() as state, self._ctx.lake() as lake:
            return run_price_alerts(state, lake, as_of=day, publish=self._publish(state), now=now)

    def evaluate_view(self, principal: Principal, as_of: date | None = None) -> PriceAlertRunView:
        day = as_of or self._clock().date()
        out = self.evaluate(principal, day)
        return PriceAlertRunView(as_of=day, **out.as_dict())

    def _publish(self, state: SqliteState) -> Callable[[Event], Any]:
        if self._publisher is not None:
            return self._publisher(state)
        from stonks.notify.router import configured_router

        return configured_router(state).publish

    def check_after(self) -> int | None:
        """Minutes after the session close the check runs (REQ-NOTIF-PRICE-11)."""
        from stonks.scheduling.config import minutes_after_close, scheduler_config_from

        return minutes_after_close(scheduler_config_from(self._ctx.settings), "price_alerts")

    # ---- helpers -----------------------------------------------------------------------

    def _check_end(self, ends: date | None) -> None:
        if ends is not None and ends < self._clock().date():
            raise ValidationError("the end date is in the past")

    @staticmethod
    def _owned(state: SqliteState, principal: Principal, alert_id: str) -> sqlite3.Row:
        rows = state.sql(
            "SELECT * FROM price_alert_rules WHERE id = ? AND owner_id = ?",
            [alert_id, principal.user_id],
        )
        if not rows:
            raise NotFoundError(f"no price alert with id {alert_id!r}")
        return rows[0]

    @staticmethod
    def _seen(state: SqliteState, rule_ids: list[str]) -> dict[str, dict[str, dict[str, Any]]]:
        if not rule_ids:
            return {}
        marks = ",".join("?" for _ in rule_ids)
        rows = state.sql(f"SELECT * FROM price_alert_state WHERE rule_id IN ({marks})", rule_ids)
        out: dict[str, dict[str, dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r["rule_id"], {})[r["ticker"]] = {
                "price": float(r["last_price"]),
                "observed_at": r["last_observed_at"],
            }
        return out

    @staticmethod
    def _fired(state: SqliteState, rule_ids: list[str]) -> dict[str, tuple[datetime | None, int]]:
        """When each rule last fired and how often."""
        if not rule_ids:
            return {}
        marks = ",".join("?" for _ in rule_ids)
        rows = state.sql(
            "SELECT rule_id, MAX(created_at) AS last_at, COUNT(*) AS n FROM price_alert_events"
            f" WHERE rule_id IN ({marks}) GROUP BY rule_id",
            rule_ids,
        )
        return {
            r["rule_id"]: (_aware(r["last_at"]) if r["last_at"] else None, int(r["n"]))
            for r in rows
        }
