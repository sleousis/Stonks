"""The ``telegram`` notification channel.

A user's target is their linked chat. The channel runs whenever the bot
token is set (sending needs no polling). It is on by default for linked
users and a fallback for ``high`` urgency, like email and the webhook.
Payloads stay minimal: the title and one line. Under them sit at most two
buttons (REQ-NOTIF-TG-11): Open, which opens the alert in the console, and
Mute this strategy for a day. No button trades. Telegram only takes a public
``https`` address on a button, so without one the link stays in the text.

A send that Telegram refuses with 403 (the person blocked the bot or left
the chat) is ``gone``: the link is removed. 429 and server errors retry.
A 401 means Telegram refused the bot token itself (REQ-NOTIF-TG-14): the
token is marked refused, admins get one alert, and the channel has no
targets until the token changes (:mod:`stonks.telegram.token_state`).

Telegram's limits are paced before they are hit (REQ-NOTIF-DELIV-10): at
most :data:`PER_SECOND` messages a second across chats and one a second
per chat (:class:`Pacer`). A message over the limit is not sent: the
channel answers ``later`` and the worker puts it back in the outbox with
no attempt counted.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from stonks.logging import get_logger
from stonks.notify.channels import Channel, DeliveryResult, register_channel
from stonks.notify.events import Message
from stonks.notify.settings import NotifySettings
from stonks.store.state import SqliteState
from stonks.telegram.api import Button, HttpTelegramApi, TelegramApi, TelegramApiError
from stonks.telegram.buttons import mute_button
from stonks.telegram.links import LinkStore
from stonks.telegram.settings import bot_token
from stonks.telegram.token_state import REFUSED_STATUS, mark_refused, token_refused

_log = get_logger("stonks.telegram.channel")


#: Telegram's bot limits: about 30 messages a second across chats and one a
#: second per chat (https://core.telegram.org/bots/faq). Kept under both.
PER_SECOND = 25
PER_CHAT_SECONDS = 1.0


class Pacer:
    """Paces sends to Telegram's limits. :meth:`reserve` answers 0 and
    counts the send when it may go now, else the seconds to wait. Each
    channel has its own: the delivery worker builds its channels once and
    is the one sender to Telegram."""

    def __init__(
        self,
        per_second: int = PER_SECOND,
        per_chat_seconds: float = PER_CHAT_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._per_second = per_second
        self._per_chat = per_chat_seconds
        self._clock = clock
        self._sent: deque[float] = deque()
        self._chats: dict[str, float] = {}
        self._lock = threading.Lock()

    def reserve(self, chat_id: str) -> float:
        with self._lock:
            now = self._clock()
            while self._sent and now - self._sent[0] >= 1.0:
                self._sent.popleft()
            wait = 0.0
            if len(self._sent) >= self._per_second:
                wait = self._sent[0] + 1.0 - now
            last = self._chats.get(chat_id)
            if last is not None:
                wait = max(wait, last + self._per_chat - now)
            if wait > 0:
                return wait
            self._sent.append(now)
            self._chats[chat_id] = now
            if len(self._chats) > 10_000:  # forget chats quiet for a while
                self._chats = {c: t for c, t in self._chats.items() if now - t < self._per_chat}
            return 0.0


def format_message(message: Message, base_url: str | None = None, *, with_link: bool = True) -> str:
    lines = [message.title]
    if message.body:
        lines.append(message.body)
    if message.open_link and with_link:
        lines.append(f"{message.words('Open')}: {(base_url or '').rstrip('/')}{message.open_link}")
    return "\n".join(lines)


def open_url(message: Message, base_url: str | None) -> str | None:
    """The alert's address for the Open button, or ``None`` when Telegram
    would refuse it: it wants ``https`` on a public host name."""
    base = (base_url or "").rstrip("/")
    parts = urlsplit(base)
    if not message.open_link or parts.scheme != "https" or "." not in (parts.hostname or ""):
        return None
    return f"{base}{message.open_link}"


def message_buttons(message: Message, base_url: str | None) -> list[Button]:
    url = open_url(message, base_url)
    out = [Button(message.words("Open"), url=url)] if url else []
    if message.strategy_id is not None and message.notification_id is not None:
        out.append(mute_button(message.notification_id, message.language))
    return out


@register_channel("telegram")
class TelegramChannel(Channel):
    default_enabled = True
    fallback = True

    def __init__(
        self, api: TelegramApi, *, base_url: str | None = None, pacer: Pacer | None = None
    ) -> None:
        self._api = api
        self._base_url = base_url
        #: The last send came back 401: :meth:`on_failed` marks the token.
        self._token_refused = False
        self._pacer = pacer if pacer is not None else Pacer()

    def __repr__(self) -> str:
        return "TelegramChannel()"

    @classmethod
    def offered(cls) -> bool:
        return bot_token() is not None

    @classmethod
    def from_settings(cls, settings: NotifySettings) -> TelegramChannel | None:
        token = bot_token()
        if token is None:
            return None
        return cls(HttpTelegramApi(token), base_url=settings.outbox.public_base_url)

    def targets(self, state: SqliteState, user_id: str) -> list[str]:
        if token_refused(state):
            return []
        link = LinkStore(state).for_user(user_id)
        return [link.chat_id] if link is not None else []

    def resolve(self, state: SqliteState, user_id: str, target_id: str) -> Any | None:
        if token_refused(state):
            return None
        link = LinkStore(state).for_user(user_id)
        return link.chat_id if link is not None and link.chat_id == target_id else None

    def send(self, message: Message, target: str) -> DeliveryResult:
        wait = self._pacer.reserve(target)
        if wait > 0:
            return DeliveryResult.later(wait)
        try:
            self._send(message, target)
        except TelegramApiError as exc:
            error = self.redact(str(exc))
            if exc.status == REFUSED_STATUS:
                self._token_refused = True
                return DeliveryResult.dead(error)
            # 403: blocked or left. A 400 only when the chat is gone; any
            # other bad request (a message too long, ...) keeps the link.
            if exc.status == 403 or (exc.status == 400 and "chat not found" in error.lower()):
                return DeliveryResult.gone(error)
            if exc.retryable:
                return DeliveryResult.retry(error, exc.retry_after)
            return DeliveryResult.dead(error)
        return DeliveryResult.sent()

    def _send(self, message: Message, target: str) -> None:
        buttons = message_buttons(message, self._base_url)
        has_open = any(b.url for b in buttons)
        try:
            self._api.send_message(
                target, format_message(message, self._base_url, with_link=not has_open), buttons
            )
        except TelegramApiError as exc:
            # A button Telegram refuses must not cost the alert.
            if exc.status != 400 or not buttons or "chat not found" in str(exc).lower():
                raise
            _log.warning("telegram.buttons_refused", error=self.redact(str(exc)))
            self._api.send_message(target, format_message(message, self._base_url))

    def on_failed(
        self,
        state: SqliteState,
        user_id: str,
        target_id: str,
        result: DeliveryResult,
        now: datetime,
    ) -> None:
        if self._token_refused:
            self._token_refused = False
            mark_refused(state, now=now)
            return
        if result.outcome != "gone":
            return
        link = LinkStore(state).for_user(user_id)
        if link is not None and link.chat_id == target_id:
            LinkStore(state).unlink_user(user_id, actor="service:telegram", reason="gone")
            _log.warning("telegram.unlinked_gone", user_id=user_id)

    def redact(self, text: str) -> str:
        token = bot_token()
        return text.replace(token, "***") if token else text
