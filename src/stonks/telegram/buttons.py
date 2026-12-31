"""Buttons under a Telegram alert (REQ-NOTIF-TG-11).

A button carries one action and a notification id, never an order, a ticker
or an amount. :data:`ACTIONS` is the closed list of what a press may do:
mute the alert's strategy for a day, or end that mute. Anything else is
refused, so no button can trade. Approving a ticket, stopping trading and
every other change stay behind a typed command or the web app.

A press acts as the linked user. The notification must be theirs, so a
forwarded or forged button from another chat does nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from stonks.app.context import AppContext
from stonks.app.strategy_names import strategy_names
from stonks.i18n import translated
from stonks.notify.mutes import MUTE_FOR, MuteStore
from stonks.store.state import SqliteState
from stonks.telegram.api import Button, TelegramUpdate
from stonks.telegram.links import LinkStore

#: Everything a button may do.
ACTIONS = ("mute", "unmute")

_STALE = "This button no longer works."


def mute_button(notification_id: int, language: str | None = None) -> Button:
    words = translated("notifications", "Mute this strategy for a day", language)
    return Button(words, data=f"mute:{notification_id}")


def _unmute_button(notification_id: int) -> Button:
    return Button("Unmute", data=f"unmute:{notification_id}")


@dataclass(frozen=True)
class ButtonAnswer:
    text: str
    buttons: tuple[Button, ...] = ()


class ButtonHandler:
    def __init__(
        self, context: AppContext, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._ctx = context
        self._clock = clock

    def handle(self, update: TelegramUpdate) -> ButtonAnswer:
        from stonks.telegram.commands import HELP_UNLINKED, principal_for

        if update.chat_type != "private":
            return ButtonAnswer("Stonks only answers private chats.")
        action, _, raw_id = (update.button or "").partition(":")
        if action not in ACTIONS or not raw_id.isdecimal():
            return ButtonAnswer(_STALE)
        with self._ctx.state() as state:
            link = LinkStore(state).for_chat(update.chat_id)
            if link is None:
                return ButtonAnswer(HELP_UNLINKED)
            if principal_for(state, link.user_id) is None:
                return ButtonAnswer("Your Stonks account is not active.")
            strategy_id = _strategy_of(state, link.user_id, int(raw_id))
            if strategy_id is None:
                return ButtonAnswer(_STALE)
            name = strategy_names(state, [strategy_id])[strategy_id]
            mutes = MuteStore(state)
            if action == "unmute":
                mutes.unmute(link.user_id, strategy_id)
                return ButtonAnswer(f"Alerts from {name} are on again.")
            now = self._clock()
            mutes.mute(link.user_id, strategy_id, until=now + MUTE_FOR, now=now)
        return ButtonAnswer(
            f"Muted {name} for a day, on every channel. Its alerts still show in your Inbox,"
            " and urgent alerts about real money still come.",
            (_unmute_button(int(raw_id)),),
        )


def _strategy_of(state: SqliteState, user_id: str, notification_id: int) -> str | None:
    """The strategy of one of the person's own notifications."""
    rows = state.sql(
        "SELECT strategy_id FROM notification_outbox WHERE id = ? AND user_id = ?",
        [notification_id, user_id],
    )
    return rows[0]["strategy_id"] if rows else None
