"""The :class:`TelegramApi` seam and its HTTP implementation.

Only this module talks HTTP to Telegram. The rest of the package sees our
own :class:`TelegramUpdate` and :class:`TelegramApiError`, never a raw Bot
API payload. The token is part of every Bot API URL, so every error text
is scrubbed of it before it leaves this module.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import requests

#: Telegram's limit on one message's text.
MAX_TEXT = 4096
#: Telegram's limit on what one button sends back.
MAX_BUTTON_DATA = 64


@dataclass(frozen=True)
class Button:
    """One button under a message: it opens ``url``, or sends ``data`` (at
    most 64 bytes) back to the bot. There is no button that trades."""

    text: str
    url: str | None = None
    data: str | None = None

    def __post_init__(self) -> None:
        if (self.url is None) == (self.data is None):
            raise ValueError("a button opens a url or sends data")
        if self.data is not None and len(self.data.encode()) > MAX_BUTTON_DATA:
            raise ValueError(f"button data is at most {MAX_BUTTON_DATA} bytes")


@dataclass(frozen=True)
class TelegramUpdate:
    """One incoming text message or pressed button (other kinds are skipped)."""

    update_id: int
    chat_id: str
    text: str
    username: str | None = None
    #: ``private``, ``group``, ``supergroup`` or ``channel``.
    chat_type: str = "private"
    #: A pressed button: what it carried, and the id to answer it with.
    button: str | None = None
    callback_id: str | None = None


@dataclass(frozen=True)
class UpdateBatch:
    """What one ``getUpdates`` brought: the updates the bot can read, and
    the highest id of all that came, read or not, so that every one of them
    is confirmed (``None``: nothing came)."""

    updates: tuple[TelegramUpdate, ...] = ()
    last_id: int | None = None


class TelegramApiError(RuntimeError):
    """A Bot API call failed. ``status`` is the HTTP status (or the Bot
    API's ``error_code``), ``None`` for a network failure. ``retryable``
    says whether trying again later may work."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        retryable: bool = True,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.retry_after = retry_after


class TelegramApi(ABC):
    @abstractmethod
    def get_updates(self, offset: int | None, timeout: int) -> UpdateBatch:
        """Updates with an id >= ``offset``, waiting up to ``timeout``
        seconds for one. Passing a later offset confirms the earlier ones."""

    @abstractmethod
    def send_message(self, chat_id: str, text: str, buttons: Sequence[Button] = ()) -> None:
        """Send plain text (no markup) to ``chat_id``, with ``buttons``
        under it, one a row."""

    @abstractmethod
    def answer_button(self, callback_id: str) -> None:
        """Tell Telegram a pressed button was handled, so it stops waiting."""


def _button(button: Button) -> dict[str, str]:
    if button.url is not None:
        return {"text": button.text, "url": button.url}
    return {"text": button.text, "callback_data": button.data or ""}


def clip(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


def _update_id(raw: Any) -> int | None:
    found = raw.get("update_id") if isinstance(raw, dict) else None
    return found if isinstance(found, int) else None


def parse_update(raw: Any) -> TelegramUpdate | None:
    """Our update for a Bot API update dict, or ``None`` for anything that
    is not a text message or a pressed button."""
    update_id = _update_id(raw)
    if update_id is None:
        return None
    if isinstance(raw.get("callback_query"), dict):
        return _parse_button(update_id, raw["callback_query"])
    message = raw.get("message") or raw.get("edited_message")
    if not isinstance(message, dict):
        return None
    chat = message.get("chat")
    text = message.get("text")
    if not isinstance(chat, dict) or chat.get("id") is None or not isinstance(text, str):
        return None
    sender = message.get("from")
    username = (sender.get("username") if isinstance(sender, dict) else None) or chat.get(
        "username"
    )
    return TelegramUpdate(
        update_id=update_id,
        chat_id=str(chat["id"]),
        text=text,
        username=str(username) if username else None,
        chat_type=str(chat.get("type") or "private"),
    )


def _parse_button(update_id: int, query: dict[str, Any]) -> TelegramUpdate | None:
    message = query.get("message")
    chat = message.get("chat") if isinstance(message, dict) else None
    data, callback_id = query.get("data"), query.get("id")
    if not isinstance(chat, dict) or chat.get("id") is None:
        return None
    if not isinstance(data, str) or callback_id is None:
        return None
    return TelegramUpdate(
        update_id=update_id,
        chat_id=str(chat["id"]),
        text="",
        chat_type=str(chat.get("type") or "private"),
        button=data,
        callback_id=str(callback_id),
    )


class HttpTelegramApi(TelegramApi):
    """The Bot API over HTTPS (``requests``)."""

    def __init__(
        self,
        token: str,
        *,
        base_url: str = "https://api.telegram.org",
        timeout_seconds: float = 10.0,
        session: Any | None = None,
    ) -> None:
        if not token:
            raise ValueError("the Telegram bot needs STONKS_TELEGRAM_BOT_TOKEN")
        self._token = token
        self._base = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._session = session or requests.Session()

    def __repr__(self) -> str:
        return f"HttpTelegramApi(base_url={self._base!r}, token='***')"

    def redact(self, text: str) -> str:
        return text.replace(self._token, "***")

    def get_updates(self, offset: int | None, timeout: int) -> UpdateBatch:
        body: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            body["offset"] = offset
        result = self._call("getUpdates", body, wait=timeout)
        raws = result if isinstance(result, list) else []
        ids = [i for i in map(_update_id, raws) if i is not None]
        updates = [u for u in map(parse_update, raws) if u is not None]
        return UpdateBatch(tuple(updates), max(ids, default=None))

    def send_message(self, chat_id: str, text: str, buttons: Sequence[Button] = ()) -> None:
        body: dict[str, Any] = {
            "chat_id": chat_id,
            "text": clip(text),
            "disable_web_page_preview": True,
        }
        if buttons:
            body["reply_markup"] = {"inline_keyboard": [[_button(b)] for b in buttons]}
        self._call("sendMessage", body)

    def answer_button(self, callback_id: str) -> None:
        self._call("answerCallbackQuery", {"callback_query_id": callback_id})

    def _call(self, method: str, body: dict[str, Any], *, wait: float = 0.0) -> Any:
        url = f"{self._base}/bot{self._token}/{method}"
        try:
            resp = self._session.post(url, json=body, timeout=self._timeout + wait)
        except requests.RequestException as exc:
            raise TelegramApiError(
                self.redact(f"{method}: {type(exc).__name__}: {exc}"), retryable=True
            ) from None
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        if resp.status_code < 400 and isinstance(payload, dict) and payload.get("ok"):
            return payload.get("result")
        status = payload.get("error_code") if isinstance(payload, dict) else None
        status = status if isinstance(status, int) else resp.status_code
        description = payload.get("description", "") if isinstance(payload, dict) else ""
        params = payload.get("parameters") if isinstance(payload, dict) else None
        retry_after = params.get("retry_after") if isinstance(params, dict) else None
        raise TelegramApiError(
            self.redact(f"{method}: HTTP {status}: {description}"[:300]),
            status=status,
            retryable=status == 429 or status >= 500,
            retry_after=float(retry_after) if isinstance(retry_after, int | float) else None,
        )
