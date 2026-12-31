"""DeliveryWorker: sends what the router queued, outside any producer's
transaction, so a push-service outage never blocks a tick.

One pass (:meth:`DeliveryWorker.run_once`):

0. **Expire the stale** in one UPDATE before anything is claimed
   (REQ-NOTIF-DELIV-13): after an outage or a restore every row past its
   category's TTL ends ``expired`` at once, never a flood of old alerts, and
   each person gets one feed note that says how many were not delivered.
1. **Claim** due rows (``pending``, ``deferred``, ``failed``, or ``sending``
   whose lease ran out, i.e. a worker that crashed mid-send) in one UPDATE,
   ``high`` urgency first, then ``normal``, then ``low`` (REQ-NOTIF-DELIV-8),
   setting ``sending`` with a lease and the worker's own ``claimed_by``
   token. Two workers never claim the same row. Before each send the worker
   renews the lease of the rows it still holds, and sends only those: when a
   slow batch outlasted the lease and another worker claimed a row, the
   first one skips it. Every status write checks the token too.
   Delivery is at-least-once: a crash after a send but before the row is
   marked sends it again, and the push ``Topic`` collapses such repeats.
2. **Expire.** A row whose notification is older than its category's TTL
   ends ``expired`` and is never sent, on any channel (REQ-NOTIF-DELIV-7):
   after retries, quiet hours or an outage a stale signal says nothing.
3. **Quiet hours.** ``low``/``normal`` rows for a user inside their quiet
   hours go back to ``deferred`` until the window ends (in the user's time
   zone). ``high`` always goes.
4. **Burst** (REQ-NOTIF-ROUTE-12). A ``low``/``normal`` row that would be
   more than ``burst_limit`` messages of one category to one person on one
   channel within ``burst_window_minutes`` is held to the end of the
   window. Its feed row is already there. The held rows go out together.
5. **Digest.** Rows held by quiet hours or a burst that come due together
   for the same user, channel and target go out as one "N notifications"
   message.
6. **Cancel at send time** (REQ-NOTIF-DELIV-11): a row whose recipient
   is disabled or deleted, whose channel the person turned off for that
   category after publish, or whose push device or Telegram link is gone
   ends ``cancelled`` (nothing failed, so never ``dead``) and is not sent.
   The recipient is checked again right before each send, so a disable
   during a slow batch still stops it.
7. **Send** and record: ``sent``; ``retry`` becomes ``failed`` with
   exponential backoff (``Retry-After`` honoured) until ``max_attempts``,
   then ``dead``; ``dead`` and ``gone`` are dead at once (the channel hook
   revokes a gone push subscription); ``later`` (a channel that paces
   itself, like Telegram) goes back to the outbox with no attempt counted.
8. **Account emails** (sign-up, reset, security) go last, a few a pass with
   a time budget (:func:`stonks.signup.mailer.deliver_account_emails`), so
   a slow mail server never holds back an alert.
9. **Stop.** When the stop event is set (a restart), the pass ends after the
   send in progress, every row it claimed but did not send goes back to the
   outbox at once (:meth:`DeliveryWorker.release`), and no new row is
   claimed. So no notice is lost or sent twice across a restart
   (REQ-OPS-CD-52).

:meth:`DeliveryWorker.run_forever` also records when it last ran
(``notification_heartbeat``), which the health report reads
(REQ-NOTIF-OPS-2).

A worker holds one ``SqliteState`` connection, so build it on the thread
that runs it (SQLite connections are per thread).
"""

from __future__ import annotations

import json
import math
import threading
import time
import uuid
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields, replace
from datetime import datetime, timedelta
from typing import Any

from stonks.i18n import translated
from stonks.i18n.reader import reader_language
from stonks.logging import get_logger
from stonks.notify.channels import Channel, DeliveryResult
from stonks.notify.events import TTL_SECONDS, Message
from stonks.notify.heartbeat import Heartbeat
from stonks.notify.prefs import PreferenceStore
from stonks.notify.router import Clock, iso, utcnow
from stonks.notify.settings import OutboxSettings
from stonks.notify.store import redact_text
from stonks.store.state import SqliteState

_log = get_logger("stonks.notify.worker")

_ERROR_MAX = 500

#: ``last_error`` of a row held by a burst: why it has not gone yet.
BURST_HELD = "held: many messages in a few minutes"

#: The feed note's dedupe key after deliveries expired (REQ-NOTIF-DELIV-13).
EXPIRED_NOTE_KEY = "notify:expired"

#: Claim order (REQ-NOTIF-DELIV-8). A row whose notification is gone sorts last.
_URGENCY_RANK = "CASE o.urgency WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END"

#: Statuses a worker may still send.
_QUEUED = "('pending', 'deferred', 'failed', 'sending')"


@dataclass
class WorkerStats:
    sent: int = 0
    retried: int = 0
    dead: int = 0
    deferred: int = 0
    skipped: int = 0
    cancelled: int = 0
    expired: int = 0
    #: Held by a burst (REQ-NOTIF-ROUTE-12).
    held: int = 0
    #: Put back by a channel that paces itself.
    paced: int = 0

    @property
    def total(self) -> int:
        not_sent = self.skipped + self.cancelled + self.expired + self.held + self.paced
        return self.sent + self.retried + self.dead + self.deferred + not_sent


class DeliveryWorker:
    def __init__(
        self,
        state: SqliteState,
        channels: Mapping[str, Channel],
        settings: OutboxSettings | None = None,
        *,
        clock: Clock = utcnow,
    ) -> None:
        self._state = state
        self._channels = dict(channels)
        self._settings = settings if settings is not None else OutboxSettings()
        self._clock = clock
        self._prefs = PreferenceStore(state)
        self._heartbeat = Heartbeat(state)
        #: Written to ``claimed_by`` on every row this worker claims.
        self.token = uuid.uuid4().hex
        #: Set by :meth:`run_forever`: a pass stops between sends once set.
        self._stop: threading.Event | None = None

    def run_forever(
        self,
        stop: threading.Event,
        interval_seconds: float = 5.0,
        *,
        active: Callable[[], bool] | None = None,
    ) -> None:
        """Deliver until ``stop`` is set; sleeps only when a pass found nothing.
        ``active``, when given, is asked before each pass: a pass it turns
        down sends nothing (a standby worker, ``scheduling.delivery``).
        On the way out the rows it still holds go back to the outbox."""
        self._stop = stop
        soon = False  # a channel paced rows: they are due again in about a second
        try:
            while not stop.is_set():
                try:
                    busy = False
                    if active is None or active():
                        self._heartbeat.beat(self._clock())
                        stats = self.run_once()
                        busy = stats.total > 0
                        soon = soon or stats.paced > 0
                except Exception as exc:  # keep the loop alive; the next pass retries
                    _log.error("notify.worker.pass_failed", error_type=type(exc).__name__)
                    busy = False
                if not busy:
                    stop.wait(min(1.0, interval_seconds) if soon else interval_seconds)
                    soon = False
        finally:
            try:
                self.release()
            except Exception as exc:  # the lease still frees them later
                _log.error("notify.worker.release_failed", error_type=type(exc).__name__)

    @property
    def stopping(self) -> bool:
        return self._stop is not None and self._stop.is_set()

    def run_paced(
        self, max_seconds: float, *, sleep: Callable[[float], None] = time.sleep
    ) -> WorkerStats:
        """One pass, then more while a channel that paces itself (Telegram,
        one message a second per chat) put rows back, for at most
        ``max_seconds``. For a pass run from cron or the shell: the next one
        may be a minute away."""
        stats = self.run_once()
        waits = math.ceil(max_seconds)
        while stats.paced and waits > 0 and not self.stopping:
            waits -= 1
            sleep(1.0)
            more = self.run_once()
            for f in fields(WorkerStats):
                if f.name != "paced":
                    setattr(stats, f.name, getattr(stats, f.name) + getattr(more, f.name))
            stats.paced = more.paced
        return stats

    def release(self) -> int:
        """Put every row this worker claimed and has not finished back in
        the outbox, due now, so the next worker sends it without waiting
        for the lease. A row held by quiet hours stays ``deferred``."""
        now = iso(self._clock())
        cur = self._state.execute(
            "UPDATE notification_deliveries SET"
            " status = CASE WHEN deferred = 1 THEN 'deferred' ELSE 'pending' END,"
            " next_attempt_at = ?, updated_at = ?, claimed_by = NULL"
            " WHERE status = 'sending' AND claimed_by = ?",
            [now, now, self.token],
        )
        released = cur.rowcount or 0
        if released:
            _log.info("notify.worker.released", deliveries=released)
        return released

    def run_once(self) -> WorkerStats:
        stats = WorkerStats()
        try:
            self._deliveries(stats)
        finally:
            # After the alerts, so a mail server that hangs never holds back
            # a ticket or a halt. A fault above does not keep them either.
            if not self.stopping:
                stats.sent += self._account_emails()
        return stats

    def _deliveries(self, stats: WorkerStats) -> None:
        now = self._clock()
        expired = self._expire_stale(now)
        stats.expired += sum(len(ids) for ids in expired.values())
        try:
            rows = self._claim(now)
            if rows:
                self._pass(rows, now, stats, expired)
        finally:
            self._note_expired(expired, now)

    def _pass(
        self, rows: list[dict], now: datetime, stats: WorkerStats, expired: dict[str, set[int]]
    ) -> None:
        notes = self._notifications({r["notification_id"] for r in rows})
        rows = sorted(rows, key=lambda r: (_rank(notes.get(r["notification_id"])), r["id"]))
        quiet_cache: dict[str, Any] = {}
        recipients: dict[str, bool] = {}
        digests: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
        singles: list[dict] = []
        for row in rows:
            note = notes.get(row["notification_id"])
            if note is None:  # the notification was deleted with its user
                self._finish(row, "skipped", now, error="notification removed")
                stats.skipped += 1
                continue
            reason = self._cancel_reason(row, note, recipients)
            if reason is not None:
                self._finish(row, "cancelled", now, error=reason)
                stats.cancelled += 1
                continue
            if self._left(note, now) <= 0:
                self._finish(row, "expired", now, error="too old to send")
                stats.expired += 1
                expired.setdefault(row["user_id"], set()).add(row["notification_id"])
                continue
            if note["urgency"] != "high":
                end = self._quiet_end(row["user_id"], now, quiet_cache)
                if end is not None:
                    self._hold(row, end, now, None)
                    stats.deferred += 1
                    continue
                if not row["deferred"]:
                    until = self._burst_until(row, note, now)
                    if until is not None:
                        self._hold(row, until, now, BURST_HELD)
                        stats.held += 1
                        continue
            if row["deferred"]:
                digests[(row["user_id"], row["channel"], row["target_id"])].append(row)
            else:
                singles.append(row)
        for row in singles:
            if self.stopping:
                break
            self._deliver([row], self._message(notes[row["notification_id"]], now), now, stats)
        for (user_id, _, _), group in digests.items():
            if self.stopping:
                break
            if len(group) == 1:
                message = self._message(notes[group[0]["notification_id"]], now)
            else:
                ttl = max(self._left(notes[r["notification_id"]], now) for r in group)
                covers = sorted({notes[r["notification_id"]]["category"] for r in group})
                burst = all(r["last_error"] == BURST_HELD for r in group)
                message = Message.digest(user_id, len(group), ttl, tuple(covers), burst=burst)
            self._deliver(group, message, now, stats)

    def _hold(self, row: dict, until: datetime, now: datetime, why: str | None) -> None:
        """Back to ``deferred`` until ``until``, sent with the others held
        then. ``why`` stays in ``last_error``: a burst, or quiet hours (None)."""
        self._state.execute(
            "UPDATE notification_deliveries SET status = 'deferred', deferred = 1,"
            " next_attempt_at = ?, last_error = ?, updated_at = ?, claimed_by = NULL"
            " WHERE id = ? AND claimed_by = ?",
            [iso(until), why, iso(now), row["id"], self.token],
        )

    def _burst_until(self, row: dict, note: dict, now: datetime) -> datetime | None:
        """When a row that is part of a burst may go, or None when it goes
        now (REQ-NOTIF-ROUTE-12). A burst is more than ``burst_limit``
        notifications of one category for one person on one channel and
        target within ``burst_window_minutes``. The rows over the limit
        wait for the end of the window, all of them for the same time, so
        the channel sends one summary."""
        s = self._settings
        window = timedelta(minutes=s.burst_window_minutes)
        since = datetime.fromisoformat(note["created_at"]) - window
        [before] = self._state.sql(
            "SELECT COUNT(*) AS n FROM notification_deliveries d"
            " JOIN notification_outbox o ON o.id = d.notification_id"
            " WHERE d.user_id = ? AND d.channel = ? AND d.target_id = ? AND o.category = ?"
            " AND o.id < ? AND o.created_at > ?"
            " AND d.status NOT IN ('cancelled', 'expired', 'skipped')",
            [
                row["user_id"],
                row["channel"],
                row["target_id"],
                note["category"],
                note["id"],
                iso(since),
            ],
        )
        if before["n"] < s.burst_limit:
            return None
        [held] = self._state.sql(
            "SELECT MIN(next_attempt_at) AS at FROM notification_deliveries"
            " WHERE user_id = ? AND channel = ? AND target_id = ? AND status = 'deferred'"
            " AND last_error = ? AND next_attempt_at > ?",
            [row["user_id"], row["channel"], row["target_id"], BURST_HELD, iso(now)],
        )
        if held["at"] is not None:
            return datetime.fromisoformat(held["at"])
        return now + window

    # ---- expiring ---------------------------------------------------------------

    def _expire_stale(self, now: datetime) -> dict[str, set[int]]:
        """Every queued row past its category's TTL ends ``expired`` in one
        UPDATE, before any claim, so a long outage never sends old alerts.
        A row another worker holds under a live lease is left to it, and a
        row of a person who may no longer get alerts is left to the cancel
        step. Returns the notification ids that expired, per person."""
        cases = " OR ".join("(o.category = ? AND o.created_at <= ?)" for _ in TTL_SECONDS)
        params: list[Any] = []
        for category, ttl in TTL_SECONDS.items():
            params += [category, iso(now - timedelta(seconds=ttl))]
        cur = self._state.execute(
            "UPDATE notification_deliveries SET status = 'expired', last_error = 'too old to send',"
            " updated_at = ?, claimed_by = NULL"
            f" WHERE status IN {_QUEUED}"
            " AND (status != 'sending' OR next_attempt_at <= ?)"
            " AND user_id IN (SELECT id FROM users WHERE status = 'active' AND kind = 'human'"
            "   AND deleted_at IS NULL)"
            " AND EXISTS (SELECT 1 FROM notification_outbox o"
            f"   WHERE o.id = notification_deliveries.notification_id AND ({cases}))"
            " RETURNING user_id, notification_id",
            [iso(now), iso(now), *params],
        )
        out: dict[str, set[int]] = {}
        for r in cur.fetchall():
            out.setdefault(str(r["user_id"]), set()).add(int(r["notification_id"]))
        if out:
            _log.warning(
                "notify.delivery.expired",
                people=len(out),
                notifications=sum(len(ids) for ids in out.values()),
            )
        return out

    def _note_expired(self, expired: dict[str, set[int]], now: datetime) -> None:
        """One feed note per person whose notifications expired: "N
        notifications were not delivered while delivery was down". While
        the note is unread it is updated, never repeated. Never raises."""
        for user_id in sorted(expired):
            try:
                self._note_one(user_id, now)
            except Exception as exc:  # a note must not stop delivery
                _log.error("notify.worker.expired_note_failed", error_type=type(exc).__name__)

    def _note_one(self, user_id: str, now: datetime) -> None:
        with self._state.transaction():
            rows = self._state.sql(
                "SELECT id, created_at FROM alerts WHERE user_id = ? AND dedupe_key = ?"
                " AND read_at IS NULL AND cleared_at IS NULL ORDER BY id DESC LIMIT 1",
                [user_id, EXPIRED_NOTE_KEY],
            )
            since = rows[0]["created_at"] if rows else iso(now)
            [found] = self._state.sql(
                "SELECT COUNT(DISTINCT notification_id) AS n FROM notification_deliveries"
                " WHERE user_id = ? AND status = 'expired' AND updated_at >= ?",
                [user_id, since],
            )
            count = int(found["n"])
            if not count:
                return
            noun = "notification was" if count == 1 else "notifications were"
            message = (
                f"{count} {noun} not delivered while delivery was down. "
                "They were too old to send. Your feed has each one."
            )
            context = json.dumps({"expired": count}, sort_keys=True)
            if rows:
                self._state.execute(
                    "UPDATE alerts SET message = ?, context_json = ? WHERE id = ?",
                    [message, context, rows[0]["id"]],
                )
                return
            self._state.execute(
                "INSERT INTO alerts (level, title, message, context_json, created_at, user_id,"
                " category, dedupe_key) VALUES ('warning', ?, ?, ?, ?, ?, 'system', ?)",
                [
                    "Some notifications were not sent",
                    message,
                    context,
                    iso(now),
                    user_id,
                    EXPIRED_NOTE_KEY,
                ],
            )

    def _account_emails(self) -> int:
        """Account emails (sign-up, reset) end the same pass, a few at a
        time, through the email channel's SMTP transport
        (``stonks.signup.mailer``)."""
        from stonks.notify.smtp import EmailChannel
        from stonks.signup.mailer import deliver_account_emails, env_box

        email = self._channels.get("email")
        if not isinstance(email, EmailChannel):
            return 0

        try:
            with email.account_mail() as session:
                return deliver_account_emails(
                    self._state,
                    session,
                    env_box(),
                    clock=self._clock,
                    lease_seconds=self._settings.lease_seconds,
                    stopping=lambda: self.stopping,
                )
        except Exception as exc:  # never block notifications on account mail
            _log.error("notify.worker.account_emails_failed", error_type=type(exc).__name__)
            return 0

    # ---- claiming ---------------------------------------------------------------

    def _claim(self, now: datetime) -> list[dict]:
        lease = now + timedelta(seconds=self._settings.lease_seconds)
        cur = self._state.execute(
            "UPDATE notification_deliveries SET status = 'sending', next_attempt_at = ?,"
            " updated_at = ?, claimed_by = ?"
            " WHERE id IN (SELECT d.id FROM notification_deliveries d"
            "   LEFT JOIN notification_outbox o ON o.id = d.notification_id"
            f"   WHERE d.status IN {_QUEUED} AND d.next_attempt_at <= ?"
            f"   ORDER BY {_URGENCY_RANK}, d.next_attempt_at, d.id LIMIT ?)"
            " RETURNING id, notification_id, user_id, channel, target_id, attempts, deferred,"
            " last_error",
            [iso(lease), iso(now), self.token, iso(now), self._settings.batch_size],
        )
        rows = [dict(r) for r in cur.fetchall()]
        return sorted(rows, key=lambda r: r["id"])

    def _renew(self, rows: list[dict]) -> list[dict]:
        """The rows this worker still holds, their lease renewed from now.
        A row another worker claimed after this one's lease ran out is
        dropped, so it is never sent twice."""
        now = self._clock()
        lease = now + timedelta(seconds=self._settings.lease_seconds)
        marks = ", ".join("?" for _ in rows)
        cur = self._state.execute(
            "UPDATE notification_deliveries SET next_attempt_at = ?, updated_at = ?"
            f" WHERE id IN ({marks}) AND status = 'sending' AND claimed_by = ?"
            " RETURNING id",
            [iso(lease), iso(now), *[r["id"] for r in rows], self.token],
        )
        held = {r["id"] for r in cur.fetchall()}
        if len(held) < len(rows):
            _log.info(
                "notify.worker.claim_lost",
                deliveries=[r["id"] for r in rows if r["id"] not in held],
            )
        return [r for r in rows if r["id"] in held]

    def _notifications(self, ids: set[int]) -> dict[int, dict]:
        if not ids:
            return {}
        marks = ", ".join("?" for _ in ids)
        rows = self._state.sql(
            f"SELECT * FROM notification_outbox WHERE id IN ({marks})", sorted(ids)
        )
        return {r["id"]: dict(r) for r in rows}

    def _quiet_end(self, user_id: str, now: datetime, cache: dict[str, Any]) -> datetime | None:
        if user_id not in cache:
            try:
                cache[user_id] = self._prefs.settings(user_id).quiet_hours
            except ValueError:  # a malformed stored time: treat as no quiet hours
                cache[user_id] = None
        quiet = cache[user_id]
        if quiet is None or not quiet.is_quiet(now):
            return None
        return quiet.ends_after(now)

    # ---- cancelling ---------------------------------------------------------------

    def _recipient_active(self, user_id: str) -> bool:
        """Whether ``user_id`` is an active person who may still get alerts."""
        rows = self._state.sql(
            "SELECT 1 FROM users WHERE id = ? AND status = 'active' AND kind = 'human'"
            " AND deleted_at IS NULL",
            [user_id],
        )
        return bool(rows)

    def _cancel_reason(self, row: dict, note: dict, recipients: dict[str, bool]) -> str | None:
        """Why ``row`` may no longer go out, or None. A channel counts as
        turned off only on the person's own explicit choice, the same rule
        the router uses for a fallback channel."""
        user_id = row["user_id"]
        if user_id not in recipients:
            recipients[user_id] = self._recipient_active(user_id)
        if not recipients[user_id]:
            return "recipient disabled"
        choice = self._prefs.explicit(
            user_id, note["category"], row["channel"], note["strategy_id"]
        )
        if choice is False:
            return "channel turned off"
        return None

    def _cancel(self, rows: list[dict], reason: str, now: datetime, stats: WorkerStats) -> None:
        for row in rows:
            self._finish(row, "cancelled", now, error=reason)
        stats.cancelled += len(rows)
        _log.info(
            "notify.delivery.cancelled",
            user_id=rows[0]["user_id"],
            channel=rows[0]["channel"],
            deliveries=[r["id"] for r in rows],
            reason=reason,
        )

    @staticmethod
    def _left(note: dict, now: datetime) -> int:
        """Seconds the notification is still worth sending, by its category's
        TTL. Zero or less: it is too old."""
        age = (now - datetime.fromisoformat(note["created_at"])).total_seconds()
        return int(TTL_SECONDS[note["category"]] - age)

    @classmethod
    def _message(cls, note: dict, now: datetime) -> Message:
        return Message(
            notification_id=note["id"],
            user_id=note["user_id"],
            category=note["category"],
            level=note["level"],
            urgency=note["urgency"],
            title=note["title"],
            body=note["body"],
            deep_link=note["deep_link"],
            dedupe_key=note["dedupe_key"],
            ttl_seconds=cls._left(note, now),
            alert_id=note["alert_id"],
            strategy_id=note["strategy_id"],
        )

    # ---- sending ----------------------------------------------------------------

    def _deliver(
        self, rows: list[dict], message: Message, now: datetime, stats: WorkerStats
    ) -> None:
        self._heartbeat.beat(self._clock())  # a slow batch is still delivering
        rows = self._renew(rows)
        if not rows:
            return
        head = rows[0]
        user_id, name, target_id = head["user_id"], head["channel"], head["target_id"]
        if not self._recipient_active(user_id):  # disabled while this batch ran
            self._cancel(rows, "recipient disabled", now, stats)
            return
        channel = self._channels.get(name)
        if channel is None:
            result = DeliveryResult.retry(f"channel {name!r} is not configured")
        else:
            target = channel.resolve(self._state, user_id, target_id)
            if target is None:  # the push device or Telegram link is gone
                self._cancel(rows, "target removed", now, stats)
                return
            try:
                result = channel.send(self._for_reader(message), target)
            except Exception as exc:  # a channel bug must not stop the pass
                result = DeliveryResult.retry(channel.redact(f"{type(exc).__name__}: {exc}"))
        if result.outcome == "later":  # nothing was tried: no attempt counted
            wait = timedelta(seconds=max(1, math.ceil(result.retry_after or 1)))
            for row in rows:
                status = "deferred" if row["deferred"] else "pending"
                self._finish(row, status, now, error=row["last_error"], next_at=now + wait)
            stats.paced += len(rows)
            return
        error = redact_text(result.error or "")[:_ERROR_MAX] or None
        dead_before = stats.dead
        if result.outcome == "sent":
            for row in rows:
                self._finish(row, "sent", now, attempts=row["attempts"] + 1)
            stats.sent += len(rows)
            if channel is not None:
                channel.on_sent(self._state, user_id, target_id, now)
            return
        if result.outcome == "retry":
            for row in rows:
                attempts = row["attempts"] + 1
                if attempts >= self._settings.max_attempts:
                    self._finish(row, "dead", now, attempts=attempts, error=error)
                    stats.dead += 1
                else:
                    delay = self._backoff(attempts, result.retry_after)
                    self._finish(
                        row, "failed", now, attempts=attempts, error=error, next_at=now + delay
                    )
                    stats.retried += 1
        else:  # dead or gone
            for row in rows:
                self._finish(row, "dead", now, attempts=row["attempts"] + 1, error=error)
            stats.dead += len(rows)
        if channel is not None:
            channel.on_failed(self._state, user_id, target_id, result, now)
        if stats.dead > dead_before:
            _log.warning(
                "notify.delivery.failed",
                channel=name,
                user_id=user_id,
                deliveries=[r["id"] for r in rows],
                outcome=result.outcome,
                error=error,
            )

    def _for_reader(self, message: Message) -> Message:
        """``message`` with the reader's language. A digest is written here,
        so its text is put in that language too."""
        language = reader_language(self._state, message.user_id)
        if message.notification_id is not None:
            return replace(message, language=language)
        return replace(
            message,
            language=language,
            title=translated("notifications", message.title, language),
            body=translated("notifications", message.body, language),
        )

    def _backoff(self, attempts: int, retry_after: float | None) -> timedelta:
        s = self._settings
        delay = min(s.backoff_base_seconds * 2 ** (attempts - 1), s.backoff_max_seconds)
        if retry_after is not None:
            delay = max(delay, retry_after)
        return timedelta(seconds=delay)

    def _finish(
        self,
        row: dict,
        status: str,
        now: datetime,
        *,
        attempts: int | None = None,
        error: str | None = None,
        next_at: datetime | None = None,
    ) -> None:
        self._state.execute(
            "UPDATE notification_deliveries SET status = ?, attempts = ?, last_error = ?,"
            " next_attempt_at = ?, sent_at = ?, updated_at = ?, claimed_by = NULL"
            " WHERE id = ? AND claimed_by = ?",
            [
                status,
                row["attempts"] if attempts is None else attempts,
                error,
                iso(next_at or now),
                iso(now) if status == "sent" else None,
                iso(now),
                row["id"],
                self.token,
            ],
        )


def _rank(note: dict | None) -> int:
    """Send order inside a pass: ``high`` first (REQ-NOTIF-DELIV-8)."""
    urgency = note["urgency"] if note is not None else None
    return {"high": 0, "normal": 1}.get(urgency or "", 2)
