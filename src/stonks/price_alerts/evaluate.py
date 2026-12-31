"""Checking price alert rules (roadmap 20.2).

A rule watches one ticker, or every ticker of one of its owner's
watchlists, for one condition:

- ``crosses_above`` / ``crosses_below``: the price moved through ``level``
  since the last check. The last price each rule saw per ticker is kept
  (``price_alert_state``). A daily run looks at every close since then,
  oldest first, so a level that was passed and passed back while the app
  was off is found too. The first check compares with the bar before.
- ``moves_pct``: the price moved by at least ``pct`` percent, up or down,
  over the last ``window_days`` calendar days. It fires when that becomes
  true, not on every check while it stays true.
- ``earnings_within`` / ``ex_dividend_within``: the ticker reports, or goes
  ex-dividend, within ``days_ahead`` days (:mod:`stonks.price_alerts.events`).

:func:`check` is pure: one rule, one ticker, one new observation. Today the
observations are the latest daily closes in the lake, checked by the
``price_alerts`` scheduler job after the prices are ingested. While the app
streams prices, :mod:`stonks.price_alerts.live` calls it with them too.

How often a rule fires is its trigger mode (owner decision NOTIF4,
REQ-NOTIF-PRICE-8): ``once`` (the default for a new rule) turns the rule
off after the run it fired in (a watchlist rule reports every ticker of
that run); ``every`` fires on each crossing, but not again for a ticker
within ``cooldown_hours`` of its last firing. A rule with an end date
(``expires_on``) is not checked after that day and turns itself off.

A crossing rule that fired for a ticker is disarmed for it until the price
moves back past the level by its band (``rearm_pct``, 0.5 percent by
default), so a price hovering at the level does not alert every day
(REQ-NOTIF-PRICE-9). A ``moves_pct`` rule that was true once on a day is
disarmed for the rest of that day, so a run on every new minute bar tells
a move once and not every minute.

When intraday streaming is on, the ``price_alerts_intraday`` job runs the
same check on the latest 1m bar of each ticker (``intraday=True``,
REQ-NOTIF-PRICE-12), for a stream that runs in its own process, and leaves
the event rules alone. Both ways check only the alerts of a person who may use
the prices (:mod:`stonks.streaming.access`, REQ-LEAD-LIVE-1). A daily close sorts after every minute of its day, so
the evening run still reads it.

A run reads the lake once, read only, before it writes anything to the
state file (REQ-NOTIF-PRICE-16): :func:`run_price_alerts_from` opens the
lake, reads the closes, minute bars, splits, currencies and calendar events,
and closes it.

A firing is recorded once per rule, ticker and observation
(``price_alert_events``), then published to the owner through the
notification router, which dedupes by key and applies quiet hours and
channel preferences (push, email, Telegram, webhook). The payload names the
ticker, the condition, the price and the day of the close, nothing about
holdings.

An alert on a ticker with no close in the last :data:`STALE_AFTER_DAYS` days
cannot fire, so its owner is told, at most once a week.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote

import pandas as pd

from stonks.core.corporate_actions import CorporateActions, Split
from stonks.fx.units import quote_units
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.price_alerts.events import read_events, run_event_rules
from stonks.price_alerts.model import EVENT_KINDS, AlertRule, Condition, Firing, TriggerMode
from stonks.store.bars import bars_relation, prices_relation
from stonks.store.corporate_actions import LakeCorporateActions
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.streaming.access import may_use_live

__all__ = [
    "AlertRule",
    "Condition",
    "Firing",
    "Observation",
    "RunSummary",
    "TriggerMode",
    "check",
    "run_price_alerts",
]

_log = get_logger("stonks.price_alerts")

#: Extra calendar days of history loaded beyond the longest window: how long
#: the app may be off with no close left unchecked.
HISTORY_PAD_DAYS = 31
#: A ticker whose newest close is older than this many calendar days, and
#: known to the rule already, counts as one without a price.
NO_PRICE_AFTER_DAYS = 10
#: Percent a price must move back past a crossing's level before the rule
#: fires again for that ticker (REQ-NOTIF-PRICE-9).
DEFAULT_REARM_PCT = 0.5
#: Daily runs in a row without a close before a rule is flagged
#: (REQ-NOTIF-PRICE-13).
NO_PRICE_FLAG_RUNS = 5
#: At most this many tickers without a close are named in a run summary.
_NO_PRICE_NAMED = 50
_CROSSINGS = ("crosses_above", "crosses_below")
#: A latest close older than this many calendar days is stale, like the
#: tick's ``[production] max_price_staleness_days``.
STALE_AFTER_DAYS = 7
#: Tickers named in a stale price notice; the rest are counted.
_STALE_NAMED = 5


@dataclass(frozen=True)
class Observation:
    """A price seen for a ticker at a time (a daily close today, a quote later)."""

    ticker: str
    observed_at: str  # ISO date or timestamp
    price: float


@dataclass(frozen=True)
class RunSummary:
    rules: int = 0
    checked: int = 0
    fired: int = 0
    published: int = 0
    skipped_no_price: int = 0
    #: ``every`` rules that crossed again inside their cooldown.
    cooled_down: int = 0
    #: Rules that passed their end date and were turned off by this run.
    expired: int = 0
    #: Tickers of a checked rule with no close in this run (the first 50).
    no_price_tickers: tuple[str, ...] = ()
    #: Rules without a close for 5 daily runs in a row or more.
    flagged_no_price: int = 0
    #: Tickers with an alert and no recent close.
    stale: int = 0
    firings: tuple[Firing, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            "rules": self.rules,
            "checked": self.checked,
            "fired": self.fired,
            "published": self.published,
            "skipped_no_price": self.skipped_no_price,
            "cooled_down": self.cooled_down,
            "expired": self.expired,
            "no_price_tickers": list(self.no_price_tickers),
            "flagged_no_price": self.flagged_no_price,
            "stale": self.stale,
        }


def check(
    rule: AlertRule,
    observation: Observation,
    *,
    previous_price: float | None,
    history: Sequence[tuple[date, float]] = (),
    armed: bool = True,
    currency: str | None = None,
) -> Firing | None:
    """Whether ``rule`` fires for ``observation``. ``previous_price`` is the
    price the rule last saw for the ticker (crossings). ``history`` holds
    the daily closes up to and including the observation, oldest first
    (``moves_pct``). A rule that is not ``armed`` never fires: a crossing
    that fired and whose price has not moved back past its band yet, or a
    move already seen today. ``currency`` is the unit the prices are quoted
    in, named in the text."""
    price = observation.price
    if rule.condition in _CROSSINGS:
        level = rule.level
        if level is None or previous_price is None or not armed:
            return None
        if rule.condition == "crosses_above":
            fired = previous_price < level <= price
            what = f"crossed above {_money(level, currency)}"
        else:
            fired = previous_price > level >= price
            what = f"crossed below {_money(level, currency)}"
        if not fired:
            return None
        return _firing(
            rule,
            observation,
            what,
            f"was {_money(previous_price, currency)}, then {_money(price, currency)}",
        )
    if rule.pct is None or rule.window_days is None or not armed:
        return None
    now = _move(history, len(history) - 1, rule.window_days)
    if now is None or abs(now) * 100.0 < rule.pct:
        return None
    before = _move(history, len(history) - 2, rule.window_days)
    if before is not None and abs(before) * 100.0 >= rule.pct:
        return None  # still true since the last bar: it fired already
    direction = "up" if now > 0 else "down"
    return _firing(
        rule,
        observation,
        f"moved {direction} {abs(now) * 100.0:.1f}% in {rule.window_days} days",
        f"price {_money(price, currency)}, threshold {rule.pct:g}%",
    )


def crossed(rule: AlertRule, previous_price: float | None, price: float) -> bool:
    """The price passed a crossing rule's level, armed or not."""
    level = rule.level
    if rule.condition not in _CROSSINGS or level is None or previous_price is None:
        return False
    if rule.condition == "crosses_above":
        return previous_price < level <= price
    return previous_price > level >= price


def moved(rule: AlertRule, history: Sequence[tuple[date, float]]) -> bool:
    """A ``moves_pct`` rule's move is true at the end of ``history``."""
    if rule.pct is None or rule.window_days is None:
        return False
    now = _move(history, len(history) - 1, rule.window_days)
    return now is not None and abs(now) * 100.0 >= rule.pct


def rearmed(rule: AlertRule, price: float) -> bool:
    """``price`` is back past a crossing rule's level by its band, so the
    rule may fire again (REQ-NOTIF-PRICE-9). Never for ``moves_pct``."""
    level = rule.level
    if rule.condition not in _CROSSINGS or level is None:
        return False
    band = level * (DEFAULT_REARM_PCT if rule.rearm_pct is None else rule.rearm_pct) / 100.0
    if rule.condition == "crosses_above":
        return price <= level - band
    return price >= level + band


def _money(value: float, currency: str | None) -> str:
    return f"{value:g} {currency}" if currency else f"{value:g}"


def _move(history: Sequence[tuple[date, float]], end: int, window_days: int) -> float | None:
    """The return from the last close on or before ``window_days`` before
    ``history[end]`` to ``history[end]``; ``None`` without enough history."""
    if end < 1 or end >= len(history):
        return None
    day, price = history[end]
    start = day - timedelta(days=window_days)
    base = None
    for d, p in history[: end + 1]:
        if d <= start:
            base = p
    if base is None or base <= 0:
        return None
    return price / base - 1.0


def _seen_at(observation: Observation) -> str:
    """When the price was seen (REQ-NOTIF-PRICE-11): a date is a daily close."""
    if "T" in observation.observed_at:
        at = datetime.fromisoformat(observation.observed_at).astimezone(UTC)
        return f", at {at:%H:%M} UTC on {at.date().isoformat()}"
    return f", on the close of {observation.observed_at}"


def _firing(rule: AlertRule, observation: Observation, what: str, detail: str) -> Firing:
    return Firing(
        rule_id=rule.id,
        owner_id=rule.owner_id,
        ticker=observation.ticker,
        observed_at=observation.observed_at,
        price=observation.price,
        title=f"{observation.ticker} {what}",
        detail=(f"{rule.name}: " if rule.name else "") + detail + _seen_at(observation),
    )


# ---- one run over the lake's closes ---------------------------------------------------

Publish = Callable[[Event], Any]


def load_rules(state: SqliteState, as_of: date | None = None) -> list[AlertRule]:
    """Every enabled rule of an active person, watchlists resolved to their
    tickers (a missing or empty watchlist gives no ticker). With ``as_of``,
    rules whose end date is before it are left out."""
    sql = (
        "SELECT r.*, w.tickers_json FROM price_alert_rules r"
        " JOIN users u ON u.id = r.owner_id"
        " LEFT JOIN watchlists w ON w.id = r.watchlist_id AND w.owner_id = r.owner_id"
        " WHERE r.enabled = 1 AND u.status = 'active'"
    )
    params: list[Any] = []
    if as_of is not None:
        sql += " AND (r.expires_on IS NULL OR r.expires_on >= ?)"
        params.append(as_of.isoformat())
    rows = state.sql(sql + " ORDER BY r.created_at, r.id", params)
    rules: list[AlertRule] = []
    for r in rows:
        if r["target_kind"] == "ticker":
            tickers: tuple[str, ...] = (r["ticker"],)
        else:
            tickers = tuple(json.loads(r["tickers_json"] or "[]"))
        rules.append(
            AlertRule(
                id=r["id"],
                owner_id=r["owner_id"],
                condition=r["condition"],
                tickers=tickers,
                level=r["level"],
                pct=r["pct"],
                window_days=r["window_days"],
                name=r["name"],
                trigger=r["trigger_mode"],
                cooldown_hours=r["cooldown_hours"],
                days_ahead=r["days_ahead"],
                rearm_pct=r["rearm_pct"],
            )
        )
    return rules


def price_rules(rules: Iterable[AlertRule]) -> list[AlertRule]:
    """Those of ``rules`` that watch a price. An event rule reads the
    calendars (:mod:`stonks.price_alerts.events`) and never a price."""
    return [r for r in rules if r.condition not in EVENT_KINDS]


def expire_rules(state: SqliteState, as_of: date, now: datetime) -> int:
    """Turn off enabled rules whose end date is before ``as_of``."""
    cur = state.execute(
        "UPDATE price_alert_rules SET enabled = 0, updated_at = ?"
        " WHERE enabled = 1 AND expires_on IS NOT NULL AND expires_on < ?",
        [now.isoformat(timespec="seconds"), as_of.isoformat()],
    )
    return int(cur.rowcount or 0)


def load_history(
    lake: DuckDBLake, tickers: Sequence[str], as_of: date, days: int
) -> dict[str, list[tuple[date, float]]]:
    """Daily closes per ticker over the last ``days`` calendar days up to
    ``as_of``, oldest first."""
    if not tickers:
        return {}
    start = as_of - timedelta(days=days)
    window = getattr(lake, "prices_window", None)
    relation = (
        str(window(tickers, start, as_of)) if callable(window) else prices_relation(lake, tickers)
    )
    df = lake.sql(
        f"SELECT ticker, date, close FROM {relation}"
        " WHERE ticker = ANY(?) AND date <= ? AND date >= ? ORDER BY ticker, date",
        [list(tickers), as_of, start],
    )
    out: dict[str, list[tuple[date, float]]] = {}
    for rec in df.to_dict("records"):
        day: date = pd.Timestamp(rec["date"]).date()  # type: ignore[assignment]
        out.setdefault(str(rec["ticker"]), []).append((day, float(rec["close"])))
    return out


def load_minute_prices(
    lake: DuckDBLake, tickers: Sequence[str], as_of: date, now: datetime
) -> dict[str, tuple[datetime, float]]:
    """The latest 1m bar per ticker on ``as_of`` (UTC day) up to ``now``:
    ``{ticker: (bar time in UTC, close)}``. Tickers without one are left out."""
    if not tickers:
        return {}
    until = now.astimezone(UTC).replace(tzinfo=None)
    since = datetime.combine(as_of, datetime.min.time())
    df = lake.sql(
        "SELECT ticker, max(timestamp) AS ts, arg_max(close, timestamp) AS close"
        f" FROM {bars_relation(lake, tickers, '1m')}"
        " WHERE interval = '1m' AND ticker = ANY(?) AND timestamp >= ? AND timestamp <= ?"
        " GROUP BY ticker",
        [list(tickers), since, until],
    )
    out: dict[str, tuple[datetime, float]] = {}
    for rec in df.to_dict("records"):
        raw = pd.Timestamp(rec["ts"])
        if pd.isna(raw):
            continue
        stamp = datetime.fromisoformat(raw.isoformat()).replace(tzinfo=UTC)
        out[str(rec["ticker"])] = (stamp, float(rec["close"]))
    return out


@dataclass(frozen=True)
class PriceInputs:
    """Everything a run reads from the lake, read before any state write."""

    history: Mapping[str, list[tuple[date, float]]]
    splits: CorporateActions
    currencies: Mapping[str, str]
    #: Intraday runs only: the latest 1m bar per ticker.
    minutes: Mapping[str, tuple[datetime, float]] = field(default_factory=dict)


def read_inputs(
    lake: DuckDBLake,
    rules: Sequence[AlertRule],
    *,
    as_of: date,
    now: datetime,
    intraday: bool = False,
) -> PriceInputs:
    """The closes, minute bars, splits and currencies of every rule's tickers."""
    tickers = sorted({t for r in rules for t in r.tickers})
    longest = max((r.window_days or 0 for r in rules), default=0)
    return PriceInputs(
        history=load_history(lake, tickers, as_of, longest + HISTORY_PAD_DAYS),
        splits=LakeCorporateActions(lake).load(tickers),
        currencies=quote_units(lake, tickers),
        minutes=load_minute_prices(lake, tickers, as_of, now) if intraday else {},
    )


OpenLake = Callable[[], AbstractContextManager[DuckDBLake]]


def run_price_alerts(
    state: SqliteState,
    lake: DuckDBLake,
    *,
    as_of: date,
    publish: Publish,
    now: datetime | None = None,
    intraday: bool = False,
) -> RunSummary:
    """:func:`run_price_alerts_from` on a lake that is already open."""
    return run_price_alerts_from(
        state, lambda: nullcontext(lake), as_of=as_of, publish=publish, now=now, intraday=intraday
    )


def run_price_alerts_from(
    state: SqliteState,
    open_lake: OpenLake,
    *,
    as_of: date,
    publish: Publish,
    now: datetime | None = None,
    intraday: bool = False,
    live_source: str = "eodhd",
) -> RunSummary:
    """Check every enabled rule against the closes up to ``as_of`` of each
    of its tickers that it has not seen yet, or the newest one on its first
    check (``intraday``: against the latest 1m bar of the day, for tickers
    that have one, and only for people who may see ``live_source``'s
    prices). Idempotent: an observation
    a rule already saw is skipped, and a firing is recorded and published
    once. ``open_lake`` is opened once, before anything is written, and
    closed again: a run never holds the lake while it writes."""
    now = now or datetime.now(UTC)
    with state.transaction():
        expired = expire_rules(state, as_of, now)
    everything = load_rules(state, as_of)
    rules = price_rules(everything)
    if intraday:
        rules = [r for r in rules if may_use_live(state, r.owner_id, live_source)]
    # The calendars change once a day, so a minute run leaves the events alone.
    event_rules = [] if intraday else [r for r in everything if r.condition in EVENT_KINDS]
    with open_lake() as lake:
        inputs = read_inputs(lake, rules, as_of=as_of, now=now, intraday=intraday)
        events = None if intraday else read_events(state, lake, event_rules, as_of=as_of)
    seen = last_seen(state)
    watched_before: dict[str, set[str]] = {}
    for rule_id, ticker in seen:
        watched_before.setdefault(rule_id, set()).add(ticker)
    missing_before = {r["id"] for r in state.sql(_FLAGGED_SQL)} if not intraday else set()
    checked = published = no_price = cooled = flagged = 0
    firings: list[Firing] = []
    unpriced: set[str] = set()
    stale: dict[str, set[str]] = {}
    for rule in rules:
        missing: list[str] = []
        remember: list[tuple[str, Observation, bool]] = []
        outcomes: list[Firing] = []
        for ticker in rule.tickers:
            last = seen.get((rule.id, ticker))
            observed = _observations(inputs, ticker, last, as_of, intraday)
            if not intraday:
                closes = inputs.history.get(ticker)
                if not closes or (as_of - closes[-1][0]).days > STALE_AFTER_DAYS:
                    stale.setdefault(rule.owner_id, set()).add(ticker)
            if observed is None:
                if not intraday:
                    missing.append(ticker)
                continue
            if not observed:
                continue  # nothing new since the last check
            checked += 1
            splits = inputs.splits.for_ticker(ticker)
            for observation, bars in observed:
                # Earlier closes in that day's share terms, so a split is no move.
                factor = split_factors(splits, _day(observation))
                firing, armed = look(
                    rule,
                    observation,
                    [(d, c / factor(d)) for d, c in bars],
                    last.rescaled(factor) if last is not None else None,
                    currency=inputs.currencies.get(ticker),
                )
                last = Seen(observation.price, observation.observed_at, armed)
                remember.append((ticker, observation, armed))  # the newest one stays
                if firing is not None:
                    outcomes.append(firing)
                    if rule.trigger == "once":
                        break
        no_price += len(missing)
        unpriced.update(missing)
        with state.transaction():
            settled = settle(state, rule, outcomes, remember, publish, now)
            if not intraday and (missing or rule.id in missing_before):
                flagged += _note_missing(state, rule.id, missing)
            if not intraday:
                _forget(state, rule.id, watched_before.get(rule.id, set()) - set(rule.tickers))
        firings += settled.fired
        published += settled.published
        cooled += settled.cooled

    def deliver(firing: Firing) -> tuple[bool, bool]:
        with state.transaction():
            event_id = _record(state, firing, now)
        if event_id is None:
            return False, False
        event = firing_event(firing, event_id)
        return True, _publish(publish, event, rule_id=firing.rule_id)

    if events is not None:
        event_checked, event_firings, event_sent = run_event_rules(
            state,
            event_rules,
            events,
            as_of=as_of,
            now=now,
            deliver=deliver,
            switch_off=_switch_off,
        )
        checked += event_checked
        published += event_sent
        firings.extend(event_firings)
    for owner_id, names in stale.items():
        _publish(publish, stale_event(owner_id, names, as_of), owner_id=owner_id)
    summary = RunSummary(
        rules=len(rules) + len(event_rules),
        checked=checked,
        fired=len(firings),
        published=published,
        skipped_no_price=no_price,
        cooled_down=cooled,
        expired=expired,
        no_price_tickers=tuple(sorted(unpriced)[:_NO_PRICE_NAMED]),
        flagged_no_price=flagged,
        stale=len(set().union(*stale.values())),
        firings=tuple(firings),
    )
    _log.info("price_alerts.run", as_of=as_of.isoformat(), intraday=intraday, **summary.as_dict())
    return summary


@dataclass(frozen=True)
class Seen:
    """The last price a rule saw for a ticker, and whether it may fire."""

    price: float
    #: A day for its close, a time for a price during the day.
    at: str
    armed: bool

    def rescaled(self, factor: Callable[[date], float]) -> Seen:
        """In the share terms ``factor`` divides into (a split since)."""
        return replace(self, price=self.price / factor(_day_of(self.at)))


def look(
    rule: AlertRule,
    observation: Observation,
    history: Sequence[tuple[date, float]],
    last: Seen | None,
    *,
    currency: str | None,
) -> tuple[Firing | None, bool]:
    """One new price of one ticker: what fires, and whether the rule may
    fire for it next time. ``history`` ends with the price's own day."""
    if last is not None:
        previous: float | None = last.price
    else:
        previous = history[-2][1] if len(history) > 1 else None
    armed = last.armed if last is not None else True
    crossing = rule.condition in _CROSSINGS
    if not crossing and last is not None:
        # A move is told once a day: a new day starts armed.
        armed = armed or _day_of(last.at) != _day(observation)
    firing = check(
        rule,
        observation,
        previous_price=previous,
        history=history,
        armed=armed,
        currency=currency,
    )
    if not crossing:
        armed = armed and not moved(rule, history)
    elif crossed(rule, previous, observation.price):
        armed = False  # fired, cooled down or already disarmed
    elif not armed:
        armed = rearmed(rule, observation.price)
    return firing, armed


@dataclass(frozen=True)
class Settlement:
    """What the firings of one rule did."""

    fired: tuple[Firing, ...]
    published: int
    #: Firings inside the rule's cooldown, so nothing went out.
    cooled: int


def settle(
    state: SqliteState,
    rule: AlertRule,
    outcomes: Sequence[Firing],
    remember: Sequence[tuple[str, Observation, bool]],
    publish: Publish,
    now: datetime,
) -> Settlement:
    """Record each firing once, turn a ``once`` rule off, send the messages
    and keep the prices the rule saw. Runs in the caller's transaction."""
    fired: list[Firing] = []
    published = cooled = 0
    for firing in outcomes:
        if _cooling(state, rule, firing.ticker, now):
            cooled += 1
            continue
        event_id = _record(state, firing, now)
        if event_id is None:
            continue
        fired.append(firing)
        if rule.trigger == "once":
            _switch_off(state, rule.id, now)
        if _publish(publish, firing_event(firing, event_id), rule_id=firing.rule_id):
            published += 1
    _remember(state, rule.id, remember)
    return Settlement(tuple(fired), published, cooled)


def already_seen(last: str, observed_at: str) -> bool:
    """A rule that last looked at ``last`` learns nothing from ``observed_at``."""
    return _order(last) >= _order(observed_at)


def minute_stamp(at: datetime) -> str:
    """``observed_at`` of a price during the day."""
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


_FLAGGED_SQL = "SELECT id FROM price_alert_rules WHERE no_price_runs > 0"


def _observations(
    inputs: PriceInputs, ticker: str, last: Seen | None, as_of: date, intraday: bool
) -> list[tuple[Observation, list[tuple[date, float]]]] | None:
    """The prices of ``ticker`` a rule has not seen since ``last``, oldest
    first, each with the daily closes up to it. ``None`` when the run has no
    price for it at all."""
    bars = inputs.history.get(ticker) or []
    if not intraday:
        if not bars:
            return None
        newest = bars[-1][0]
        if (as_of - newest).days > NO_PRICE_AFTER_DAYS and (
            last is None or already_seen(last.at, newest.isoformat())
        ):
            return None  # the ticker stopped trading, or its prices stopped coming
        first = len(bars) - 1
        while last is not None and first > 0:
            if already_seen(last.at, bars[first - 1][0].isoformat()):
                break
            first -= 1
        return [
            (Observation(ticker, day.isoformat(), price), bars[: i + 1])
            for i, (day, price) in enumerate(bars)
            if i >= first and not (last is not None and already_seen(last.at, day.isoformat()))
        ]
    minute = inputs.minutes.get(ticker)
    if minute is None:
        return None
    stamp, price = minute
    earlier = [(d, c) for d, c in bars if d < stamp.date()]
    observed_at = minute_stamp(stamp)
    if last is not None and already_seen(last.at, observed_at):
        return []
    return [
        (
            Observation(ticker=ticker, observed_at=observed_at, price=price),
            [*earlier, (stamp.date(), price)],
        )
    ]


def _order(observed_at: str) -> str:
    """A sort key: a daily close (a bare date) comes after every minute of its day."""
    return observed_at if "T" in observed_at else f"{observed_at}T99"


def _day_of(observed_at: str) -> date:
    return date.fromisoformat(observed_at[:10])


def _day(observation: Observation) -> date:
    return _day_of(observation.observed_at)


def _note_missing(state: SqliteState, rule_id: str, missing: Sequence[str]) -> int:
    """Count one more run without a close for ``missing`` (or start again
    when every ticker had one); 1 when the rule is now flagged."""
    if not missing:
        state.execute(
            "UPDATE price_alert_rules SET no_price_runs = 0, no_price_tickers_json = NULL"
            " WHERE id = ?",
            [rule_id],
        )
        return 0
    state.execute(
        "UPDATE price_alert_rules SET no_price_runs = no_price_runs + 1,"
        " no_price_tickers_json = ? WHERE id = ?",
        [json.dumps(sorted(missing)), rule_id],
    )
    runs = state.sql("SELECT no_price_runs FROM price_alert_rules WHERE id = ?", [rule_id])
    return int(bool(runs) and int(runs[0][0]) >= NO_PRICE_FLAG_RUNS)


def split_factors(events: Sequence[object], upto: date) -> Callable[[date], float]:
    """``factor(day)``: the product of split ratios with an ex-date after
    ``day`` and on or before ``upto`` (a raw close on ``day`` divided by it
    is in ``upto``'s share terms)."""
    splits = [e for e in events if isinstance(e, Split) and e.ex_date <= upto]

    def factor(day: date) -> float:
        out = 1.0
        for s in splits:
            if s.ex_date > day:
                out *= s.ratio
        return out

    return factor


def last_seen(state: SqliteState) -> Mapping[tuple[str, str], Seen]:
    rows = state.sql(
        "SELECT rule_id, ticker, last_price, last_observed_at, armed FROM price_alert_state"
    )
    return {
        (r["rule_id"], r["ticker"]): Seen(
            float(r["last_price"]),
            r["last_observed_at"],
            bool(r["armed"]),
        )
        for r in rows
    }


def _remember(
    state: SqliteState, rule_id: str, seen: Sequence[tuple[str, Observation, bool]]
) -> None:
    if not seen:
        return
    state.con.executemany(
        "INSERT INTO price_alert_state (rule_id, ticker, last_price, last_observed_at, armed)"
        " VALUES (?, ?, ?, ?, ?) ON CONFLICT (rule_id, ticker) DO UPDATE SET"
        " last_price = excluded.last_price, last_observed_at = excluded.last_observed_at,"
        " armed = excluded.armed",
        [[rule_id, ticker, obs.price, obs.observed_at, int(armed)] for ticker, obs, armed in seen],
    )


def _forget(state: SqliteState, rule_id: str, tickers: Collection[str]) -> None:
    """``tickers`` left the rule's watchlist. One that comes back starts
    from the next close and not from those of the time in between."""
    for ticker in sorted(tickers):
        state.execute(
            "DELETE FROM price_alert_state WHERE rule_id = ? AND ticker = ?", [rule_id, ticker]
        )


def _cooling(state: SqliteState, rule: AlertRule, ticker: str, now: datetime) -> bool:
    """An ``every`` rule fired for ``ticker`` within its cooldown."""
    if rule.trigger != "every" or not rule.cooldown_hours:
        return False
    since = (now - timedelta(hours=rule.cooldown_hours)).isoformat(timespec="seconds")
    rows = state.sql(
        "SELECT 1 FROM price_alert_events WHERE rule_id = ? AND ticker = ? AND created_at > ?",
        [rule.id, ticker, since],
    )
    return bool(rows)


def _switch_off(state: SqliteState, rule_id: str, now: datetime) -> None:
    """A ``once`` rule turns itself off after the run it fired in."""
    state.execute(
        "UPDATE price_alert_rules SET enabled = 0, updated_at = ? WHERE id = ?",
        [now.isoformat(timespec="seconds"), rule_id],
    )


def _record(state: SqliteState, firing: Firing, now: datetime) -> int | None:
    """Insert the event and return its id; ``None`` when this firing is
    already recorded."""
    cur = state.execute(
        "INSERT OR IGNORE INTO price_alert_events (rule_id, owner_id, ticker, observed_at,"
        " price, detail, created_at, event_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            firing.rule_id,
            firing.owner_id,
            firing.ticker,
            firing.observed_at,
            firing.price,
            f"{firing.title}. {firing.detail}",
            now.isoformat(timespec="seconds"),
            firing.event_date,
        ],
    )
    return int(cur.lastrowid or 0) if cur.rowcount else None


def firing_event(firing: Firing, event_id: int) -> Event:
    """The notification for one firing: the owner only, deduped by rule,
    ticker and observation. It opens the ticker's page with the rule that
    fired (REQ-NOTIF-PRICE-10)."""
    return Event(
        category="price_alert",
        title=firing.title,
        body=firing.detail,
        audience=Audience.users(firing.owner_id),
        dedupe_key=f"price:{firing.rule_id}:{firing.ticker}:{firing.observed_at}",
        deep_link=f"/charts/{quote(firing.ticker, safe='')}?alert=price.{event_id}",
    )


def stale_event(owner_id: str, tickers: Collection[str], as_of: date) -> Event:
    """The notice that a person's alerts wait for a price, deduped by week:
    one message for all their tickers, repeated while it lasts."""
    names = sorted(tickers)
    shown = ", ".join(names[:_STALE_NAMED])
    if len(names) > _STALE_NAMED:
        shown += f" and {len(names) - _STALE_NAMED} more"
    year, week, _ = as_of.isocalendar()
    what = names[0] if len(names) == 1 else f"{len(names)} tickers with a price alert"
    return Event(
        category="price_alert",
        title=f"No recent price for {what}",
        body=f"Your price alerts on {shown} cannot fire until a new price arrives.",
        audience=Audience.users(owner_id),
        dedupe_key=f"price-stale:{owner_id}:{year}-W{week:02d}",
        deep_link="/notifications/price-alerts",
    )


def _publish(publish: Publish, event: Event, **about: str) -> bool:
    try:
        publish(event)
    except Exception as exc:  # alerting is a side channel
        _log.error("price_alerts.publish_failed", **about, error=str(exc))
        return False
    return True
