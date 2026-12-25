"""Structured JSON logging via structlog.

Every line, structlog's and the standard library's, passes the scrub: log
lines carry ids and counts, never passwords, tokens, emails, broker account
numbers, vendor keys or user content (REQ-API-OPS-9, REQ-QUAL-PRIV-5).
"""

from __future__ import annotations

import logging
import os
import re
import sys
import threading
import uuid
from collections.abc import Iterable, Iterator, MutableMapping
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any

import structlog

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.redact import REDACTED, mask_account, redact
from stonks.log_buffer import BufferHandler, keep_line
from stonks.log_privacy import PRIVATE_KEYS, ScrubbingFormatter, scrub_handlers

_CONFIGURED = False
#: The one processor list every logger shares. A reconfigure changes it in
#: place, so a logger cached on first use never skips the scrub.
_PROCESSORS: list[Any] = []
#: Configured secret values (vendor keys, tokens) scrubbed from every line.
_SECRETS: tuple[str, ...] = ()

#: HTTP client libraries log each request's full URL at INFO (and headers at
#: DEBUG). A URL can carry a vendor key in its query string, so these log at
#: WARNING and above whatever the app's level.
#: The websocket client logs the URL it opens (a vendor key in the query
#: string) at DEBUG.
_QUIET_HTTP_LOGGERS = ("httpx", "httpx2", "httpcore", "urllib3", "websockets")

#: Keys holding a broker account: logged masked, never in full (REQ-EXEC-X-12).
ACCOUNT_KEYS: frozenset[str] = frozenset(
    {"account", "account_id", "account_number", "account_no", "broker_account"}
)

#: Keys whose values are never logged: credentials, emails, names and user
#: content (review text, notes, CSV contents).
SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "token",
        "secret",
        "api_key",
        "apikey",
        "authorization",
        "cookie",
        "otp",
        "totp",
        "recovery_code",
        "recovery_codes",
        "private_key",
        "email",
        "iban",
        "review",
        "review_text",
        "csv",
        "csv_text",
    }
) | (PRIVATE_KEYS - ACCOUNT_KEYS)
_SENSITIVE_SUFFIXES = ("_password", "_secret", "_token", "_api_key", "_email", "_note", "_notes")


def set_log_secrets(secrets: Iterable[str]) -> None:
    """Scrub these values (``stonks.config.configured_secrets``) from every line."""
    global _SECRETS
    _SECRETS = tuple(s for s in secrets if s and len(s) >= 4)


def scrub_text(text: str) -> str:
    return redact(text, _SECRETS)


def _sensitive(key: str) -> bool:
    k = key.lower()
    return k in SENSITIVE_KEYS or k.endswith(_SENSITIVE_SUFFIXES)


def _scrub_value(key: str, value: Any) -> Any:
    if value is None:
        return None
    if key and _sensitive(key):
        return REDACTED
    if key.lower() in ACCOUNT_KEYS and isinstance(value, str):
        return mask_account(value)
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {k: _scrub_value(str(k), v) for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, list | tuple | set | frozenset):
        return [_scrub_value("", v) for v in value]  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, BaseException):
        return scrub_text(str(value))
    return value


def scrub_event(_logger: Any, _method: str, event_dict: MutableMapping[str, Any]) -> Any:
    """structlog processor: credentials, emails, accounts and content out of
    every value, the event text included."""
    for key in list(event_dict.keys()):
        event_dict[key] = _scrub_value("" if key == "event" else key, event_dict[key])
    return event_dict


class ScrubFilter(logging.Filter):
    """The same scrub for standard library records (uvicorn, libraries)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = scrub_text(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(scrub_text(a) if isinstance(a, str) else a for a in record.args)
        return True


#: The stdlib handler that writes to the log file, so a second
#: :func:`configure_logging` replaces it instead of adding another.
_FILE_HANDLER: logging.Handler | None = None


#: The day a line was written: its ``timestamp``, or the launcher's mark.
_DAY = re.compile(r'(?:"timestamp": ?"|^==== )(\d{4}-\d{2}-\d{2})', re.MULTILINE)


def _first_day(path: Path) -> datetime | None:
    """The day of the oldest dated line in a log file."""
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            found = _DAY.search(fh.read(64 * 1024))
        return datetime.fromisoformat(found[1]).replace(tzinfo=UTC) if found else None
    except (OSError, ValueError):
        return None


class RotatingLogFile:
    """A log file that rotates by size (REQ-OPS-OBS-7): past ``max_bytes``
    the file moves to ``.1``, ``.1`` to ``.2`` and so on, keeping ``files``
    files in all. One lock serializes writers, so lines from many threads
    stay whole. A rename the OS refuses (Windows, while another program
    holds the file open) is tried again at the next line, and no older file
    moves until the live one has. A line the disk refuses (full) is dropped:
    logging never raises into the app.

    With ``max_age_days`` no line outlives that age either
    (REQ-QUAL-PRIV-5): the live file rotates once its first line is a week
    old, whatever its size, and a rotated file goes once its oldest line may
    be too old."""

    #: How long one file collects lines when an age limit is set.
    SPAN = timedelta(days=7)
    #: How often a writer looks at the ages.
    AGE_CHECK = timedelta(hours=1)

    def __init__(
        self,
        path: str | Path,
        *,
        max_bytes: int,
        files: int,
        max_age_days: int | None = None,
        clock: Clock = SYSTEM_CLOCK,
    ) -> None:
        self._clock = clock
        self._max_age = None if max_age_days is None else timedelta(days=max(1, max_age_days))
        self._span = min(self.SPAN, self._max_age / 2) if self._max_age else self.SPAN
        self._checked_at: datetime | None = None
        self._since: datetime | None = None
        self.path = Path(path)
        self.max_bytes = max(1, int(max_bytes))
        self.files = max(1, int(files))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._stream: IO[str] | None = None
        self._size = self.path.stat().st_size if self.path.exists() else 0

    def write(self, text: str) -> int:
        size = len(text.encode("utf-8", "replace"))
        with self._lock:
            try:
                if self._max_age is not None:
                    self._apply_age(self._max_age)
                if self._size and self._size + size > self.max_bytes:
                    self._rotate()
                stream = self._open()
                stream.write(text)
                stream.flush()
                self._size += size
            except OSError:
                self._drop_stream()
        return len(text)

    def flush(self) -> None:
        with self._lock:
            if self._stream is not None:
                self._stream.flush()

    def close(self) -> None:
        with self._lock:
            if self._stream is not None:
                self._stream.close()
                self._stream = None

    def _drop_stream(self) -> None:
        """Forget a stream that failed, so the next line opens a fresh one."""
        stream, self._stream = self._stream, None
        if stream is not None:
            with suppress(OSError):
                stream.close()

    def _open(self) -> IO[str]:
        if self._stream is None:
            self._stream = self.path.open("a", encoding="utf-8", errors="replace")
        return self._stream

    def _apply_age(self, max_age: timedelta) -> None:
        """Rotate a live file that is a week old, and delete rotated files
        whose first line may be older than ``max_age``. Their last write is
        at most one span after their first line."""
        now = self._clock.now()
        if self._checked_at is not None and now - self._checked_at < self.AGE_CHECK:
            return
        self._checked_at = now
        if self._size == 0:
            self._since = now
        elif self._since is None:
            self._since = _first_day(self.path) or now
        if self._size and now - self._since >= self._span:
            self._rotate()
            if self._size == 0:
                self._since = now
        limit = (now - (max_age - self._span)).timestamp()
        for i in range(1, max(self.files, 2)):
            old = self._numbered(i)
            with suppress(OSError):
                if old.stat().st_mtime < limit:
                    old.unlink()

    def _rotate(self) -> None:
        self._since = None
        if self._stream is not None:
            self._stream.close()
            self._stream = None
        if self.files == 1:
            with suppress(OSError):
                self.path.open("w").close()
                self._size = 0
            return
        # The live file moves aside first: when it is in use nothing else
        # has moved, and the next line tries again.
        aside = self._numbered("rotating")
        try:
            os.replace(self.path, aside)
        except OSError:
            return
        self._size = 0
        # A file that cannot move is overwritten by the next one down.
        for i in range(self.files - 2, 0, -1):
            with suppress(OSError):
                os.replace(self._numbered(i), self._numbered(i + 1))
        with suppress(OSError):
            os.replace(aside, self._numbered(1))

    def _numbered(self, suffix: int | str) -> Path:
        return self.path.with_name(f"{self.path.name}.{suffix}")


class _Out:
    """Where structlog lines go now: the log file, or else whatever stdout is
    at that moment (stderr for a shell command, whose stdout is its result,
    REQ-API-CLI-5). A logger is cached on first use, so it holds this and not
    the stream: after a reconfigure, or once stdout is replaced, a cached
    logger would go on writing to the old one."""

    sink: RotatingLogFile | None = None
    to_stderr = False

    def _stream(self) -> Any:
        return self.sink or (sys.stderr if self.to_stderr else sys.stdout)

    def write(self, text: str) -> int:
        out = self._stream()
        return out.write(text) if out is not None else 0

    def flush(self) -> None:
        out = self._stream()
        if out is not None:
            out.flush()


_OUT = _Out()


def logs_to_stderr(on: bool = True) -> None:
    """Send the log lines of this process to stderr instead of stdout."""
    _OUT.to_stderr = on


def configure_logging(
    level: str = "INFO",
    *,
    secrets: Iterable[str] | None = None,
    file: str | Path | None = None,
    max_mb: int = 50,
    files: int = 10,
    max_age_days: int | None = None,
) -> None:
    """JSON lines through structlog. With ``file``, every line (structlog
    and the stdlib loggers, uvicorn's too) goes to that file, rotated at
    ``max_mb`` MB with ``files`` files kept and no line older than
    ``max_age_days`` (``[logging]``, REQ-OPS-OBS-7, REQ-QUAL-PRIV-5).
    Without it, structlog writes to stdout (a shell command: stderr, see
    :func:`logs_to_stderr`) and the stdlib to stderr. Every
    line is scrubbed, the file's too. ``secrets`` are the values to remove."""
    global _CONFIGURED, _FILE_HANDLER
    numeric = getattr(logging, level.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(ScrubbingFormatter(logging.Formatter("%(message)s"), scrub_text))
    logging.basicConfig(level=numeric, handlers=[handler])
    # uvicorn writes through handlers of its own, set before this runs.
    scrub_handlers("uvicorn", "uvicorn.error", scrub=scrub_text)
    for name in _QUIET_HTTP_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

    root = logging.getLogger()
    if _FILE_HANDLER is not None:
        root.removeHandler(_FILE_HANDLER)
        _FILE_HANDLER.close()
        _FILE_HANDLER = None
    sink: RotatingLogFile | None = None
    if file is not None:
        sink = RotatingLogFile(
            file, max_bytes=int(max_mb) * 1024 * 1024, files=files, max_age_days=max_age_days
        )
        handler = _SinkHandler(sink)
        handler.setFormatter(ScrubbingFormatter(logging.Formatter("%(message)s"), scrub_text))
        root.addHandler(handler)
        root.setLevel(numeric)
        for other in list(root.handlers):
            # Lines go to the file only, not twice through the console.
            if other is not handler and getattr(other, "stream", None) is sys.stderr:
                root.removeHandler(other)
        _FILE_HANDLER = handler

    if not any(isinstance(h, BufferHandler) for h in root.handlers):
        root.addHandler(BufferHandler(scrub_text))
    for each in root.handlers:  # the log file's handler too
        if not any(isinstance(f, ScrubFilter) for f in each.filters):
            each.addFilter(ScrubFilter())
    if secrets is not None:
        set_log_secrets(secrets)

    _OUT.sink = sink
    _PROCESSORS[:] = [
        structlog.contextvars.merge_contextvars,
        _renamed_request,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        _redact_chat,
        scrub_event,
        structlog.processors.JSONRenderer(),
        # Kept for the admin log page (REQ-OPS-OBS-8). Must stay last.
        keep_line,
    ]
    structlog.configure(
        processors=_PROCESSORS,
        wrapper_class=structlog.make_filtering_bound_logger(numeric),
        logger_factory=structlog.PrintLoggerFactory(file=_OUT),  # type: ignore[arg-type]
        cache_logger_on_first_use=True,
    )
    _CONFIGURED = True


class _SinkHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """A stdlib handler on a :class:`RotatingLogFile`. Closing it closes the file."""

    def __init__(self, sink: RotatingLogFile) -> None:
        super().__init__(stream=sink)  # type: ignore[arg-type]
        self.sink = sink

    def close(self) -> None:
        super().close()
        self.sink.close()


def privacy_processors() -> list[Any]:
    """The processors that keep content and secrets out of a line, for tests
    that capture events (``structlog.testing.capture_logs(processors=...)``)."""
    return [structlog.processors.format_exc_info, _redact_chat, scrub_event]


#: Loggers whose lines may carry chat content: it is redacted (CHAT-PRIV).
_CHAT_LOGGERS = ("stonks.assistant", "stonks.app.assistant")


def _redact_chat(logger: Any, method: str, event_dict: MutableMapping[str, Any]) -> Any:
    if event_dict.pop("_chat", False):
        from stonks.assistant.privacy import redact_event

        return redact_event(logger, method, event_dict)
    return event_dict


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    if not _CONFIGURED:
        configure_logging()
    logger = structlog.get_logger(name)
    if name.startswith(_CHAT_LOGGERS):
        return logger.bind(_chat=True)
    return logger


@contextmanager
def log_context(**values: Any) -> Iterator[None]:
    """Add ``values`` (a ``tick_id``, a ``run_id``) to every log line
    written inside, from any module's logger, so the lines of one action
    correlate (REQ-PORT-CC-5). A value already bound outside is kept, and
    the previous context comes back on exit."""
    current = structlog.contextvars.get_contextvars()
    fresh = {k: v for k, v in values.items() if k not in current}
    with structlog.contextvars.bound_contextvars(**fresh):
        yield


#: The header that carries a request's id between Stonks processes. The API
#: uses a signed-in caller's id on its own log lines (REQ-API-CORE-5).
REQUEST_ID_HEADER = "X-Request-Id"

#: ``[made, current]`` ids of the running request. A list, because a sync
#: route runs in a thread on a copy of the context and must still be able to
#: rename the request for every line after it.
_REQUEST: ContextVar[list[str] | None] = ContextVar("stonks_request", default=None)


@contextmanager
def request_log_context(request_id: str) -> Iterator[None]:
    """Every line written inside carries ``request_id``, or the id
    :func:`rename_request` gave the request since."""
    token = _REQUEST.set([request_id, request_id])
    try:
        with structlog.contextvars.bound_contextvars(request_id=request_id):
            yield
    finally:
        _REQUEST.reset(token)


def rename_request(request_id: str) -> None:
    """Log the running request under ``request_id`` from here on."""
    ids = _REQUEST.get()
    if ids is not None:
        ids[1] = request_id


def _renamed_request(_logger: Any, _method: str, event_dict: MutableMapping[str, Any]) -> Any:
    ids = _REQUEST.get()
    if ids is not None and event_dict.get("request_id") == ids[0]:
        event_dict["request_id"] = ids[1]
    return event_dict


def new_run_id(prefix: str) -> str:
    """A short unique id for one action's log lines, such as ``halt_1a2b...``."""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"
