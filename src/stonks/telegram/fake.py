"""An in-memory :class:`TelegramApi` for tests and local development.

Queue incoming messages with :meth:`FakeTelegramApi.push`, read what the
bot sent from :attr:`FakeTelegramApi.sent`, and make sends fail with
:attr:`FakeTelegramApi.send_error`. ``get_updates`` honours the offset the
way Telegram does: an offset confirms (drops) every earlier update.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from stonks.telegram.api import Button, TelegramApi, TelegramApiError, TelegramUpdate, UpdateBatch


@dataclass
class FakeTelegramApi(TelegramApi):
    pending: list[TelegramUpdate] = field(default_factory=list)
    sent: list[tuple[str, str]] = field(default_factory=list)
    #: The buttons of each message in :attr:`sent`.
    buttons: list[tuple[Button, ...]] = field(default_factory=list)
    #: Callback ids answered.
    answered: list[str] = field(default_factory=list)
    #: Refuse a message with buttons, as Telegram does for a bad button url.
    button_error: TelegramApiError | None = None
    #: Raised by the next sends while set.
    send_error: TelegramApiError | None = None
    #: Raised by the next ``get_updates`` while set.
    poll_error: Exception | None = None
    offsets: list[int | None] = field(default_factory=list)
    _next_id: int = 1

    def push(
        self, chat_id: str | int, text: str, *, username: str | None = None, chat_type="private"
    ) -> TelegramUpdate:
        update = TelegramUpdate(self._next_id, str(chat_id), text, username, chat_type)
        self._next_id += 1
        self.pending.append(update)
        return update

    def press(self, chat_id: str | int, data: str, *, chat_type="private") -> TelegramUpdate:
        """A person presses a button that carries ``data``."""
        update = TelegramUpdate(
            self._next_id,
            str(chat_id),
            "",
            chat_type=chat_type,
            button=data,
            callback_id=f"cb{self._next_id}",
        )
        self._next_id += 1
        self.pending.append(update)
        return update

    def get_updates(self, offset: int | None, timeout: int) -> UpdateBatch:
        self.offsets.append(offset)
        if self.poll_error is not None:
            raise self.poll_error
        if offset is not None:
            self.pending = [u for u in self.pending if u.update_id >= offset]
        last = max((u.update_id for u in self.pending), default=None)
        return UpdateBatch(tuple(self.pending), last)

    def send_message(self, chat_id: str, text: str, buttons: Sequence[Button] = ()) -> None:
        if self.send_error is not None:
            raise self.send_error
        if buttons and self.button_error is not None:
            raise self.button_error
        self.sent.append((str(chat_id), text))
        self.buttons.append(tuple(buttons))

    def answer_button(self, callback_id: str) -> None:
        self.answered.append(callback_id)

    def replies(self, chat_id: str | int) -> list[str]:
        return [text for chat, text in self.sent if chat == str(chat_id)]
