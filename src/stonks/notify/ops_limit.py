"""Rate limits for ops alerts (REQ-OPS-HLT-15).

Every ops alert goes through :class:`~stonks.notify.base.Notifier`. The
backends that reach a person (the webhook and the admins' outbox) are
limited per channel:

- the same problem (its ``dedupe_key``, else its level, title and
  message) goes out at most once per ``repeat_minutes``,
- when a channel already sent ``burst_count`` alerts in the last
  ``burst_minutes``, the next one becomes a single "Many ops alerts at
  once" summary and the rest of the burst is held.

A problem that passed and came back is a new problem: whoever reports the
recovery calls :func:`forget_problem`, so the next failure goes out at once
even when it reads the same as one from half an hour ago.

The alerts feed (the ``store`` backend) and the log are never limited, so
nothing is lost: the summary says where to read every alert. Memory is the
``ops_alert_sends`` table. When it cannot be read the alert goes out: a
lost alert is worse than a repeated one.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from stonks.config import OpsAlertLimitConfig
from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.notify.base import Notification
from stonks.store.state import SqliteState

_log = get_logger("stonks.notify.ops_limit")

__all__ = ["SUMMARY_TITLE", "OpsAlertLimiter", "alert_key", "forget_problem"]

SUMMARY_TITLE = "Many ops alerts at once"
#: Rows older than this are deleted on the next alert.
_KEEP = timedelta(days=1)


def alert_key(notification: Notification) -> str:
    """What makes two alerts "the same problem"."""
    key = notification.fields.get("dedupe_key")
    if key:
        return f"key:{key}"
    raw = f"{notification.level}\n{notification.title}\n{notification.message}"
    return f"{_title_prefix(notification.title)}{_digest(raw, 32)}"


def _digest(text: str, length: int) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


def _title_prefix(title: str) -> str:
    """What every alert with this title starts its key with."""
    return f"title:{_digest(title, 16)}:"


def forget_problem(state: SqliteState, title: str) -> None:
    """The problem alerts with this ``title`` are about is over: the next one
    is not a repeat. The rows stay, so a burst is still counted. Never
    raises: a recovery must go on without it."""
    prefix = _title_prefix(title)
    try:
        state.execute(
            "UPDATE ops_alert_sends SET alert_key = 'over:' || alert_key"
            " WHERE substr(alert_key, 1, ?) = ?",
            [len(prefix), prefix],
        )
    except Exception as exc:
        _log.warning("notify.ops_limit_not_cleared", title=title, error=str(exc))


class OpsAlertLimiter:
    def __init__(
        self,
        state_path: str | Path,
        config: OpsAlertLimitConfig,
        *,
        clock: Callable[[], datetime] = lambda: SYSTEM_CLOCK.now(),
    ) -> None:
        self._path = Path(state_path)
        self._config = config
        self._clock = clock

    def admit(self, channel: str, notification: Notification) -> Notification | None:
        """What ``channel`` should send for ``notification``: the alert
        itself, the burst summary, or None (held back). Never raises."""
        try:
            return self._admit(channel, notification)
        except Exception as exc:
            _log.warning("notify.ops_limit_unavailable", channel=channel, error=str(exc))
            return notification

    def _admit(self, channel: str, notification: Notification) -> Notification | None:
        if not self._path.exists():
            raise FileNotFoundError("no state DB")
        cfg = self._config
        now = self._clock()
        key = alert_key(notification)
        with SqliteState(self._path) as state:
            state.execute("DELETE FROM ops_alert_sends WHERE at < ?", [(now - _KEEP).isoformat()])
            since_repeat = (now - timedelta(minutes=cfg.repeat_minutes)).isoformat()
            if state.sql(
                "SELECT 1 AS x FROM ops_alert_sends WHERE channel = ? AND alert_key = ?"
                " AND outcome = 'sent' AND at > ? LIMIT 1",
                [channel, key, since_repeat],
            ):
                self._record(state, channel, key, "repeat", now)
                _log.info("notify.ops_alert_repeat", channel=channel, title=notification.title)
                return None
            since_burst = (now - timedelta(minutes=cfg.burst_minutes)).isoformat()
            rows = state.sql(
                "SELECT outcome FROM ops_alert_sends WHERE channel = ? AND at > ?"
                " AND outcome IN ('sent', 'summary')",
                [channel, since_burst],
            )
            if len(rows) >= cfg.burst_count:
                if any(r["outcome"] == "summary" for r in rows):
                    self._record(state, channel, key, "folded", now)
                    _log.info("notify.ops_alert_folded", channel=channel, title=notification.title)
                    return None
                self._record(state, channel, key, "summary", now)
                return self._summary(notification)
            self._record(state, channel, key, "sent", now)
        return notification

    def _summary(self, latest: Notification) -> Notification:
        cfg = self._config
        return Notification(
            level="error",
            title=SUMMARY_TITLE,
            message=(
                f"More than {cfg.burst_count} ops alerts in {cfg.burst_minutes} minutes."
                f" The rest of this burst is held back here. Read every alert on the Health"
                f" page. The latest: {latest.title}."
            ),
            fields={"summary": True},
        )

    @staticmethod
    def _record(state: SqliteState, channel: str, key: str, outcome: str, now: datetime) -> None:
        state.execute(
            "INSERT INTO ops_alert_sends (channel, alert_key, outcome, at) VALUES (?, ?, ?, ?)",
            [channel, key, outcome, now.isoformat()],
        )
