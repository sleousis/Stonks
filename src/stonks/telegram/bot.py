"""Long polling (roadmap 20.3): no public webhook, so a home server works.

:class:`TelegramBot` asks ``getUpdates`` for everything after the stored
offset (``telegram_bot_state``), answers each message through the
:class:`~stonks.telegram.commands.CommandHandler`, and stores the next
offset after each one. A pressed button goes to the
:class:`~stonks.telegram.buttons.ButtonHandler` instead. A restart therefore never answers a message twice.
One bad update is logged and skipped, never fatal. An update the bot cannot
read (a photo, a sticker) gets no answer, and the offset moves past it too.

:class:`HostedTelegramBot` runs the loop on a daemon thread inside
``stonks serve`` when ``[telegram].enabled`` is true and the token is set.
``stonks telegram poll`` runs the same loop in the foreground.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime

from stonks.app.context import AppContext
from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.telegram.api import (
    HttpTelegramApi,
    TelegramApi,
    TelegramApiError,
    TelegramUpdate,
)
from stonks.telegram.buttons import ButtonHandler
from stonks.telegram.commands import CommandHandler
from stonks.telegram.links import LinkStore
from stonks.telegram.settings import TelegramConfig, bot_token
from stonks.telegram.token_state import REFUSED_STATUS, clear_refused, mark_refused

_log = get_logger("stonks.telegram.bot")

#: How long the poll loop waits after Telegram refused the bot token.
_REFUSED_WAIT_SECONDS = 300.0


class TelegramBot:
    def __init__(
        self,
        api: TelegramApi,
        context: AppContext,
        config: TelegramConfig | None = None,
        *,
        handler: CommandHandler | None = None,
    ) -> None:
        self._api = api
        self._ctx = context
        self._config = config or TelegramConfig()
        self._handler = handler or CommandHandler(context, self._config)
        self._buttons = ButtonHandler(context)

    def poll_once(self, timeout: int | None = None) -> int:
        """One ``getUpdates`` round. Returns how many updates were handled."""
        with self._ctx.state() as state:
            offset = LinkStore(state).get_offset()
        wait = self._config.poll_timeout_seconds if timeout is None else timeout
        batch = self._api.get_updates(offset, wait)
        for update in sorted(batch.updates, key=lambda u: u.update_id):
            if offset is not None and update.update_id < offset:
                continue
            try:
                self._answer(update)
            except Exception as exc:
                _log.error(
                    "telegram.update_failed",
                    update_id=update.update_id,
                    error_type=type(exc).__name__,
                    error=self._redact(str(exc)),
                )
            offset = self._confirm(update.update_id)
        # Telegram sends an update again until it is confirmed, so the ones
        # the bot could not read are confirmed too.
        if batch.last_id is not None and (offset is None or batch.last_id >= offset):
            self._confirm(batch.last_id)
        return len(batch.updates)

    def _confirm(self, update_id: int) -> int:
        """Store and return the offset that confirms ``update_id``."""
        offset = update_id + 1
        with self._ctx.state() as state:
            LinkStore(state).set_offset(offset)
        return offset

    def _answer(self, update: TelegramUpdate) -> None:
        if update.button is not None:
            try:
                answer = self._buttons.handle(update)
            finally:
                if update.callback_id is not None:
                    self._api.answer_button(update.callback_id)
            self._api.send_message(update.chat_id, answer.text, answer.buttons)
            return
        reply = self._handler.handle(update)
        if reply:
            self._api.send_message(update.chat_id, reply)

    def _redact(self, text: str) -> str:
        token = bot_token()
        return text.replace(token, "***") if token else text


def build_bot(context: AppContext, config: TelegramConfig) -> TelegramBot | None:
    """The bot over the real Bot API, or ``None`` without a token."""
    token = bot_token()
    if token is None:
        return None
    api = HttpTelegramApi(token, base_url=config.api_base_url, timeout_seconds=10.0)
    return TelegramBot(api, context, config)


class HostedTelegramBot:
    """The poll loop on a daemon thread (``start`` / ``stop``)."""

    def __init__(
        self, context: AppContext, config: TelegramConfig, *, bot: TelegramBot | None = None
    ) -> None:
        self._ctx = context
        self._config = config
        self._bot = bot
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        #: When the last ``getUpdates`` call came back (``None``: none yet).
        self.last_poll_at: datetime | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        """Start polling when enabled and configured. Returns whether it runs."""
        if self.running or not self._config.enabled:
            return self.running
        bot = self._bot or build_bot(self._ctx, self._config)
        if bot is None:
            _log.warning("telegram.not_started", reason="STONKS_TELEGRAM_BOT_TOKEN is not set")
            return False
        self._bot = bot
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="telegram-bot", daemon=True)
        self._thread.start()
        _log.info("telegram.started")
        return True

    def stop(self, timeout: float = 1.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
        self._thread = None

    def _mark_refused(self) -> None:
        try:
            with self._ctx.state() as state:
                mark_refused(state, now=SYSTEM_CLOCK.now())
        except Exception as exc:  # never let the mark stop the loop
            _log.error("telegram.mark_refused_failed", error_type=type(exc).__name__)

    def _clear_refused(self) -> bool:
        """Drop a mark left by an earlier refusal. False: try again later."""
        try:
            with self._ctx.state() as state:
                clear_refused(state)
            return True
        except Exception as exc:  # never let the mark stop the loop
            _log.error("telegram.clear_refused_failed", error_type=type(exc).__name__)
            return False

    def _run(self) -> None:
        assert self._bot is not None
        accepted = False  # Telegram took the token since the last refusal
        while not self._stop.is_set():
            try:
                self._bot.poll_once()
                self.last_poll_at = datetime.now(UTC)
                accepted = accepted or self._clear_refused()
            except TelegramApiError as exc:
                _log.warning("telegram.poll_failed", status=exc.status, error=str(exc))
                wait = exc.retry_after or self._config.error_backoff_seconds
                if exc.status == REFUSED_STATUS:  # the token itself (REQ-NOTIF-TG-14)
                    self._mark_refused()
                    accepted = False
                    # The same token fails the same way: ask rarely until a restart.
                    wait = max(wait, _REFUSED_WAIT_SECONDS)
                self._stop.wait(wait)
            except Exception as exc:
                _log.error("telegram.poll_crashed", error_type=type(exc).__name__)
                self._stop.wait(self._config.error_backoff_seconds)
