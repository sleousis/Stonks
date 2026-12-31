"""NotificationRouter: turns one :class:`Event` into per-user outbox rows.

For every active human user in the event's audience, inside the caller's
transaction (so producers enqueue atomically with the event itself):

1. **Dedupe.** A user gets a given ``dedupe_key`` once: a unique index on
   ``(user_id, dedupe_key)`` over active rows makes a re-run tick send
   nothing twice, even from two processes. With a dedupe window, keys older
   than the window are retired first so the event can fire again.
2. **In-app.** An ``alerts`` row (the user's feed), always, whatever the
   preferences or quiet hours.
3. **Outbox.** A ``notification_outbox`` row with the minimal payload.
4. **Deliveries.** One ``notification_deliveries`` row per enabled channel
   and target (each push device). ``high`` urgency with no working push
   device falls back to the fallback channels (webhook, email) unless the
   user turned them off for that category.

Only a real-money portfolio's events may be ``high`` urgency (owner
decision NOTIF8, REQ-NOTIF-TRADE-10): high urgency bypasses quiet hours,
so an event about a paper portfolio is published as ``normal`` whatever
its producer asked. Events about no portfolio (a global halt, a test
notification) keep their urgency.

Every event about a portfolio carries its id and whether it trades real
money (REQ-NOTIF-ROUTE-11). The outbox title, which every channel sends,
then starts with ``PAPER`` or ``LIVE``. A signal is stamped for each
follower by the books their follows name. The feed row keeps the plain
title and stores the book in its context, so the console shows a stamp.

What the channels send never states an amount of money
(REQ-NOTIF-TRADE-7, REQ-QUAL-PRIV-9): the outbox title and body go through
:func:`outgoing_text`. The feed keeps the full text, since it is read
inside the signed-in console.
A person who turns on hidden amounts (REQ-BOOKS-INT-5) also gets numbers
written like money with no currency masked, in every category but the
market ones.

A strategy the person muted (:mod:`stonks.notify.mutes`) gets its feed row
and no delivery. A category they get as a daily summary is held for it
(:mod:`stonks.notify.digest`). ``high`` urgency skips both.

Quiet hours are applied at delivery time by the worker, so a change to a
user's quiet hours affects everything still queued. Title and body are
redacted (configured secrets, credential query params, bearer tokens)
before anything is stored.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Literal, get_args
from urllib.parse import quote

from stonks.i18n import read_catalogues, translated
from stonks.i18n.reader import reader_language
from stonks.logging import get_logger
from stonks.notify.amounts import MARKET_CATEGORIES, hide_amounts, hide_for_category
from stonks.notify.channels import Channel
from stonks.notify.digest import DigestStore
from stonks.notify.events import (
    BODY_MAX,
    TITLE_MAX,
    Audience,
    Event,
    Urgency,
    clean_text,
    name_some,
    urgency_words,
)
from stonks.notify.mutes import MuteStore
from stonks.notify.outbox import add_deliveries
from stonks.notify.prefs import PreferenceStore
from stonks.notify.settings import NotifySettings, OutboxSettings
from stonks.notify.store import redact_text
from stonks.store.state import SqliteState

_log = get_logger("stonks.notify.router")

Clock = Callable[[], datetime]
SignalKind = Literal["entry", "exit", "increase", "decrease", "risk"]
SIGNAL_KINDS: tuple[str, ...] = get_args(SignalKind)


def utcnow() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime) -> str:
    """The one timestamp format of the outbox: UTC, seconds, ``+00:00``, so
    string comparison is time comparison."""
    return dt.astimezone(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class PublishResult:
    notification_ids: tuple[int, ...] = ()
    deduped_user_ids: tuple[str, ...] = ()
    deliveries: int = 0


class NotificationRouter:
    def __init__(
        self,
        state: SqliteState,
        channels: Mapping[str, Channel],
        settings: OutboxSettings | None = None,
        *,
        clock: Clock = utcnow,
        secrets: Callable[[], Iterable[str]] = tuple,
        real_money: Callable[[SqliteState, str], bool] | None = None,
    ) -> None:
        self._state = state
        self._channels = dict(channels)
        self._settings = settings if settings is not None else OutboxSettings()
        self._clock = clock
        self._secrets = secrets
        self._prefs = PreferenceStore(state)
        self._digests = DigestStore(state)
        self._mutes = MuteStore(state)
        self._real_money = real_money if real_money is not None else portfolio_is_real_money

    @property
    def state(self) -> SqliteState:
        return self._state

    def publish(self, event: Event) -> PublishResult:
        live: dict[str, bool] = {}  # one answer per book for this event
        event = self._with_book(event, live)
        event = self._paper_is_never_high(event)
        now = self._clock()
        secrets = [s for s in self._secrets() if s]
        title = redact_text(event.title, secrets)
        body = redact_text(event.body, secrets)
        full = tuple(redact_text(t, secrets) for t in event.uncut or (title, body))
        ids: list[int] = []
        deduped: list[str] = []
        deliveries = 0
        read_catalogues("notifications")
        with self._state.transaction():
            for user_id in self.resolve(event.audience):
                book = self._book_for(user_id, event, live)
                # transaction-io: the package's word lists, read before this block
                out = self._publish_one(user_id, event, title, body, full, now, book)
                if out is None:
                    deduped.append(user_id)
                else:
                    ids.append(out[0])
                    deliveries += out[1]
        return PublishResult(tuple(ids), tuple(deduped), deliveries)

    def _is_live(self, portfolio_id: str, cache: dict[str, bool]) -> bool:
        if portfolio_id not in cache:
            cache[portfolio_id] = self._real_money(self._state, portfolio_id)
        return cache[portfolio_id]

    def _with_book(self, event: Event, cache: dict[str, bool]) -> Event:
        """The event with its book's PAPER or LIVE answer (REQ-NOTIF-ROUTE-11)."""
        if event.portfolio_id is None or event.live is not None:
            return event
        return replace(event, live=self._is_live(event.portfolio_id, cache))

    def _book_for(self, user_id: str, event: Event, cache: dict[str, bool]) -> bool | None:
        """Whether this user's copy is about real money: the event's book,
        else for a signal the books of the user's follows of the strategy
        (a follow with no book moves no money). ``None``: about no book."""
        if event.live is not None:
            return event.live
        if event.category != "signal" or event.strategy_id is None:
            return None
        modes = event.audience.modes if event.audience.kind == "subscribers" else ()
        sql = (
            "SELECT DISTINCT portfolio_id FROM subscriptions WHERE user_id = ?"
            " AND strategy_id = ? AND enabled = 1 AND portfolio_id IS NOT NULL"
        )
        params: list[str] = [user_id, event.strategy_id]
        if modes:
            sql += f" AND mode IN ({', '.join('?' for _ in modes)})"
            params += list(modes)
        rows = self._state.sql(sql, params)
        return any(self._is_live(str(r["portfolio_id"]), cache) for r in rows)

    def _paper_is_never_high(self, event: Event) -> Event:
        """``high`` only for a real-money portfolio (REQ-NOTIF-TRADE-10)."""
        if event.urgency != "high" or event.portfolio_id is None or event.live:
            return event
        return replace(event, urgency="normal")

    # ---- audience -------------------------------------------------------------

    def resolve(self, audience: Audience) -> list[str]:
        """Active human users in ``audience``, sorted, without repeats."""
        active = "u.status = 'active' AND u.kind = 'human'"
        if audience.kind == "users":
            marks = ", ".join("?" for _ in audience.user_ids)
            rows = self._state.sql(
                f"SELECT u.id FROM users u WHERE u.id IN ({marks}) AND {active}",
                list(audience.user_ids),
            )
        elif audience.kind == "owner":
            rows = self._state.sql(
                "SELECT u.id FROM portfolios p JOIN users u ON u.id = p.owner_id"
                f" WHERE p.id = ? AND {active}",
                [audience.portfolio_id],
            )
        elif audience.kind == "admins":
            rows = self._state.sql(f"SELECT u.id FROM users u WHERE u.role = 'admin' AND {active}")
        else:
            modes = audience.modes or ("notify",)
            marks = ", ".join("?" for _ in modes)
            rows = self._state.sql(
                "SELECT DISTINCT s.user_id AS id FROM subscriptions s"
                " JOIN users u ON u.id = s.user_id"
                f" WHERE s.strategy_id = ? AND s.enabled = 1 AND s.mode IN ({marks})"
                f" AND {active}",
                [audience.strategy_id, *modes],
            )
        return sorted({r["id"] for r in rows})

    # ---- one user ---------------------------------------------------------------

    def _publish_one(
        self,
        user_id: str,
        event: Event,
        title: str,
        body: str,
        full: tuple[str, ...],
        now: datetime,
        live: bool | None,
    ) -> tuple[int, int] | None:
        key = event.dedupe_key
        if key is not None:
            window = self._settings.dedupe_window_hours
            if window is not None:
                self._state.execute(
                    "UPDATE notification_outbox SET dedupe_active = 0"
                    " WHERE user_id = ? AND dedupe_key = ? AND dedupe_active = 1"
                    " AND created_at <= ?",
                    [user_id, key, iso(now - timedelta(hours=window))],
                )
            seen = self._state.sql(
                "SELECT 1 FROM notification_outbox"
                " WHERE user_id = ? AND dedupe_key = ? AND dedupe_active = 1",
                [user_id, key],
            )
            if seen:
                return None
        sent_title = outgoing_text(stamped_title(title, live), event.category)
        sent_body = outgoing_text(body, event.category)
        hidden = self._prefs.settings(user_id).hide_amounts
        if hidden:
            sent_title = hide_for_category(sent_title, event.category)
            sent_body = hide_for_category(sent_body, event.category)
        language = reader_language(self._state, user_id)
        if language is not None:
            # Amounts are masked in the English text, whose words the masks
            # know, and the masked text is then put in the reader's language.
            def masked(text: str) -> str:
                out = outgoing_text(text, event.category)
                return hide_for_category(out, event.category) if hidden else out

            said_title = in_language(masked(full[0]), language, TITLE_MAX)
            if said_title is not None:
                sent_title = stamped_title(said_title, live)
            sent_body = in_language(masked(full[1]), language, BODY_MAX) or sent_body
            title = in_language(full[0], language, TITLE_MAX) or title
            body = in_language(full[1], language, BODY_MAX) or body
        try:
            nid = self._state.execute(
                "INSERT INTO notification_outbox (user_id, category, level, urgency, title, body,"
                " deep_link, strategy_id, portfolio_id, dedupe_key, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    user_id,
                    event.category,
                    event.level,
                    event.urgency,
                    sent_title,
                    sent_body,
                    event.deep_link,
                    event.strategy_id,
                    event.portfolio_id,
                    key,
                    iso(now),
                ],
            ).lastrowid
        except sqlite3.IntegrityError as exc:
            # Another process enqueued the same key between our check and
            # insert. Any other integrity failure is a bug: let it raise.
            if key is None or "UNIQUE" not in str(exc):
                raise
            return None
        assert nid is not None
        about: dict[str, object] = {
            "deep_link": event.deep_link,
            "notification_id": nid,
            # The feed announces a new high urgency row to screen readers
            # (REQ-NOTIF-FEED-8).
            "urgency": event.urgency,
        }
        if live is not None:  # the feed's PAPER or LIVE stamp (REQ-NOTIF-FEED-7)
            about.update(portfolio_id=event.portfolio_id, live=live)
        context = json.dumps(about, sort_keys=True)
        alert_id = self._state.execute(
            "INSERT INTO alerts (level, title, message, context_json, created_at, user_id,"
            " category, dedupe_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [event.level, title, body, context, iso(now), user_id, event.category, key],
        ).lastrowid
        self._state.execute(
            "UPDATE notification_outbox SET alert_id = ? WHERE id = ?", [alert_id, nid]
        )
        targets = self.targets(user_id, event)
        if event.urgency != "high" and targets:
            if self._mutes.muted_until(user_id, event.strategy_id, now=now) is not None:
                return nid, 0  # the feed row only
            if self._prefs.settings(user_id).paused_at(now) is not None:
                return nid, 0  # paused (REQ-NOTIF-PREF-10): the feed row only
            if self._digests.enabled(user_id, event.category):
                self._digests.hold(nid, user_id, event.category, now=now)
                return nid, 0
        return nid, add_deliveries(self._state, nid, user_id, targets, now=now)

    def targets(self, user_id: str, event: Event) -> list[tuple[str, str]]:
        """Where the person's switches send ``event``: ``(channel, target id)``."""
        out: list[tuple[str, str]] = []
        chosen: set[str] = set()
        for name, channel in sorted(self._channels.items()):
            if name in event.skip_channels:
                continue
            if self._prefs.enabled(
                user_id, event.category, name, event.strategy_id, default=channel.default_enabled
            ):
                chosen.add(name)
                out += [(name, t) for t in channel.targets(self._state, user_id)]
        push = self._channels.get("webpush")
        has_push = push is not None and bool(push.targets(self._state, user_id))
        if event.urgency == "high" and not has_push:
            for name, channel in sorted(self._channels.items()):
                if not channel.fallback or name in chosen or name in event.skip_channels:
                    continue
                if self._prefs.explicit(user_id, event.category, name, event.strategy_id) is False:
                    continue
                out += [(name, t) for t in channel.targets(self._state, user_id)]
        return out


#: A text in another language may be this much longer than the English one
#: before it is cut.
_LONGER = 1.4


def in_language(text: str, language: str, limit: int) -> str | None:
    """``text`` in ``language``, or ``None`` when it has no such words."""
    said = translated("notifications", text, language)
    return None if said == text else clean_text(said, round(limit * _LONGER))


#: Categories about a person's books: a plain ``10123.00`` in their text is a
#: book's value, so it is hidden with no currency beside it too.
BOOK_CATEGORIES = frozenset({"signal", "order", "risk", "fill", "briefing"})


def outgoing_text(text: str, category: str) -> str:
    """``text`` as push, email, Telegram and the webhook send it: no amount
    of money. Market alerts keep their numbers, which are public prices."""
    if category in MARKET_CATEGORIES:
        return text
    return hide_amounts(text, bare=category in BOOK_CATEGORIES)


def stamped_title(title: str, live: bool | None) -> str:
    """``PAPER · title`` or ``LIVE · title``: the stamp is the first word on
    every channel. ``title`` itself for an event about no book."""
    from stonks.production.live.stamp import stamp_label

    if live is None:
        return title
    return clean_text(f"{stamp_label(live)} · {title}", round(TITLE_MAX * _LONGER) + 8)


def portfolio_is_real_money(state: SqliteState, portfolio_id: str) -> bool:
    """Whether ``portfolio_id`` trades real money: its live stage, or the
    default portfolio on a live system broker (``production.live.real_money``).
    A failure to tell reads as real money, so an alert never loses urgency
    by mistake."""
    from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
    from stonks.production.live.real_money import portfolio_trades_real_money
    from stonks.production.live.stages import get_stage, trades_real_money

    try:
        if portfolio_id != DEFAULT_PORTFOLIO_ID:  # the stage alone decides
            return trades_real_money(get_stage(state, portfolio_id))
        return portfolio_trades_real_money(state, _app_settings(), portfolio_id)
    except Exception as exc:
        _log.warning("notify.router.real_money_unknown", portfolio_id=portfolio_id, error=str(exc))
        return True


def _app_settings() -> object:
    from stonks.config import load_settings

    return load_settings()


def configured_router(
    state: SqliteState, settings: NotifySettings | None = None
) -> NotificationRouter:
    """A router over every channel ``settings`` (default: the environment,
    :meth:`NotifySettings.from_env`) configures, so producers outside a
    request (halt trips, the quit rule, tick signals) queue real deliveries
    and not only feed rows."""
    from stonks.notify.channels import build_channels

    notify = settings if settings is not None else NotifySettings.from_env()
    return NotificationRouter(state, build_channels(notify), notify.outbox, secrets=notify.secrets)


# ---- signals (called by the signal phase, step S5) -------------------------------


#: What a signal alert says about its strategy (REQ-NOTIF-TRADE-11).
SIGNAL_STANDING: dict[str, str] = {
    "shadow": "On trial: an untested strategy, with no real money.",
    "active": "From an approved strategy.",
}


@dataclass(frozen=True)
class SignalNotice:
    strategy_id: str
    ticker: str
    kind: SignalKind
    as_of: str  # ISO date of the tick
    urgency: Urgency | None = None
    #: A plain one-line reason (the signal phase's ``explain``), shown in the body.
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in SIGNAL_KINDS:
            raise ValueError(f"unknown signal kind {self.kind!r}")
        if not self.strategy_id or not self.ticker or not self.as_of:
            raise ValueError("a signal needs a strategy, a ticker and an as-of date")


def _signal_event(router: NotificationRouter, notice: SignalNotice) -> Event:
    from stonks.app.strategy_names import strategy_names
    from stonks.production.signals import signal_action

    rows = router.state.sql("SELECT status FROM strategies WHERE id = ?", [notice.strategy_id])
    status = rows[0]["status"] if rows else None
    name = strategy_names(router.state, [notice.strategy_id])[notice.strategy_id]
    action = signal_action(notice.kind, notice.ticker)
    # Written for the follower (NB-10): the strategy's name, then what to do,
    # then the strategy's standing (REQ-NOTIF-TRADE-11). A reason with
    # pressure words is replaced by the plain action: a signal never hurries.
    reason = notice.reason
    if reason and urgency_words(reason):
        reason = None
    standing = SIGNAL_STANDING.get(status or "", "")
    tail = f"{' ' + standing if standing else ''} Decided on {notice.as_of}."
    body = clean_text(reason or f"{action}.", BODY_MAX - len(tail)) + tail
    event_id = _signal_event_id(router, notice)
    return Event(
        category="signal",
        title=f"{name}: {action[:1].lower()}{action[1:]}",
        body=body,
        audience=Audience.subscribers(notice.strategy_id),
        urgency=notice.urgency,
        dedupe_key=(f"signal:{notice.strategy_id}:{notice.ticker}:{notice.kind}:{notice.as_of}"),
        # The ticker's page with the signal that fired (REQ-UX-XAREA-5). A
        # pick with no stored signal opens the strategy's page.
        deep_link=(
            f"/charts/{quote(notice.ticker, safe='')}?alert=signal.{event_id}"
            if event_id is not None
            else f"/strategies/{quote(notice.strategy_id, safe='')}"
        ),
        strategy_id=notice.strategy_id,
    )


def _signal_event_id(router: NotificationRouter, notice: SignalNotice) -> int | None:
    """The stored signal the notice is about, or None without one."""
    rows = router.state.sql(
        "SELECT id FROM signal_events"
        " WHERE as_of = ? AND strategy_id = ? AND ticker = ? AND kind = ?",
        [notice.as_of, notice.strategy_id, notice.ticker, notice.kind],
    )
    return int(rows[0]["id"]) if rows else None


def notify_signal(
    router: NotificationRouter,
    *,
    strategy_id: str,
    ticker: str,
    kind: SignalKind,
    as_of: str,
    urgency: Urgency | None = None,
) -> PublishResult:
    """Tell a strategy's notify-mode subscribers about one signal event.

    Idempotent per ``(strategy, ticker, kind, as_of)``: a re-run tick sends
    nothing twice. The payload names the ticker, the kind and the strategy,
    never sizes or prices.
    """
    notice = SignalNotice(strategy_id, ticker, kind, as_of, urgency)
    return router.publish(_signal_event(router, notice))


@dataclass(frozen=True)
class RebalanceNotice:
    """One ranking strategy's whole rebalance in one alert
    (REQ-LEAD-RANK-16): the names to buy and to sell, each with its rank
    in the universe that day (``None`` when it has none, such as a name
    that left the universe)."""

    strategy_id: str
    as_of: str  # ISO date of the tick
    buys: tuple[tuple[str, int | None], ...]
    sells: tuple[tuple[str, int | None], ...]
    #: Names ranked that day (``None``: not known).
    ranked: int | None = None

    def __post_init__(self) -> None:
        if not self.strategy_id or not self.as_of:
            raise ValueError("a rebalance needs a strategy and an as-of date")
        if not self.buys and not self.sells:
            raise ValueError("a rebalance needs a name to buy or to sell")


def _ranked_names(names: Sequence[tuple[str, int | None]]) -> str:
    return name_some(f"{t} #{r}" if r is not None else f"{t} (unranked)" for t, r in names)


def rebalance_text(notice: RebalanceNotice) -> tuple[str, str]:
    """``(title words, body)`` of a rebalance, before the strategy's name
    and standing: ``buy 2, sell 1`` and ``Buy NVDA.US #1, AAPL.US #4. Sell
    XOM.US #212. Ranks out of 480.``"""
    parts = []
    words = []
    if notice.buys:
        parts.append(f"Buy {_ranked_names(notice.buys)}.")
        words.append(f"buy {len(notice.buys)}")
    if notice.sells:
        parts.append(f"Sell {_ranked_names(notice.sells)}.")
        words.append(f"sell {len(notice.sells)}")
    if notice.ranked:
        parts.append(f"Ranks out of {notice.ranked}.")
    return ", ".join(words), " ".join(parts)


def notify_rebalance(router: NotificationRouter, notice: RebalanceNotice) -> PublishResult:
    """Tell a ranking strategy's notify-mode subscribers about one
    rebalance in one alert. Idempotent per ``(strategy, as_of)``."""
    from stonks.app.strategy_names import strategy_names

    rows = router.state.sql("SELECT status FROM strategies WHERE id = ?", [notice.strategy_id])
    status = rows[0]["status"] if rows else None
    name = strategy_names(router.state, [notice.strategy_id])[notice.strategy_id]
    words, text = rebalance_text(notice)
    standing = SIGNAL_STANDING.get(status or "", "")
    tail = f"{' ' + standing if standing else ''} Decided on {notice.as_of}."
    return router.publish(
        Event(
            category="signal",
            title=f"{name}: rebalance, {words}",
            body=clean_text(text, BODY_MAX - len(tail)) + tail,
            audience=Audience.subscribers(notice.strategy_id),
            dedupe_key=f"signal:{notice.strategy_id}:rebalance:{notice.as_of}",
            deep_link=f"/strategies/{quote(notice.strategy_id, safe='')}",
            strategy_id=notice.strategy_id,
        )
    )


def notify_signals(
    router: NotificationRouter, notices: Iterable[SignalNotice]
) -> list[PublishResult]:
    """Many signal events in one transaction (one tick's signal phase)."""
    with router.state.transaction():
        return [router.publish(_signal_event(router, n)) for n in notices]
