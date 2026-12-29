"""A deadline for broker and vendor calls made inside a request (REQ-API-ERR-12).

:func:`call_upstream` runs the call on a worker thread and waits at most
``[api] upstream_timeout_seconds`` (10). Past that, or when the provider
cannot be reached, it raises :class:`UpstreamUnavailable`: 503
``upstream_unavailable`` naming the provider, never a key, so the request
is never held open. A call that times out finishes in the background and
its result is dropped.

:class:`UpstreamSession` is the same for a broker that several calls of one
request share: they all run on one thread. A broker may keep a SQLite
connection (its live stage, IBKR's contract cache), and SQLite refuses a
connection made on another thread.
"""

from __future__ import annotations

import concurrent.futures
import threading
from collections.abc import Callable

from stonks.app.errors import AppError
from stonks.logging import get_logger

_log = get_logger("stonks.app.upstream")

#: Worker threads for upstream calls. A timed-out call keeps its thread
#: until it returns, so the pool is generous.
_MAX_WORKERS = 16
_pool: concurrent.futures.ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()


class UpstreamUnavailable(AppError):
    """503 ``upstream_unavailable``: a broker or data vendor did not answer
    in time. ``provider`` is a plain name (``IBKR``, ``EODHD``)."""

    title = "Service Unavailable"
    http_status = 503
    code = "upstream_unavailable"

    def __init__(self, provider: str, *, timed_out: bool = True) -> None:
        reason = "did not answer in time" if timed_out else "could not be reached"
        super().__init__(f"{provider} {reason}; try again in a minute")
        self.provider = provider
        self.headers = {"Retry-After": "30"}

    def problem_extensions(self) -> dict[str, str]:
        return {"provider": self.provider}


def _executor() -> concurrent.futures.ThreadPoolExecutor:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = concurrent.futures.ThreadPoolExecutor(
                max_workers=_MAX_WORKERS, thread_name_prefix="upstream"
            )
        return _pool


def call_upstream[T](provider: str, fn: Callable[[], T], *, timeout: float) -> T:
    """``fn()``, or :class:`UpstreamUnavailable` after ``timeout`` seconds or
    on a connection failure. Other errors pass through unchanged."""
    return _answer(provider, _executor().submit(fn), timeout)


class UpstreamSession:
    """One provider's calls for one request, all on one thread of their own,
    each within ``timeout`` seconds as in :func:`call_upstream`. Use it as a
    context manager: leaving it lets what :meth:`later` queued finish in the
    background, then the thread ends."""

    def __init__(self, provider: str, *, timeout: float) -> None:
        self._provider = provider
        self._timeout = timeout
        self._pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="upstream-session"
        )

    def __call__[T](self, fn: Callable[[], T]) -> T:
        return _answer(self._provider, self._pool.submit(fn), self._timeout)

    def later(self, fn: Callable[[], object]) -> None:
        """Run ``fn`` on the thread after the calls so far. Nothing waits
        for it, and an error is only logged: a clean-up."""

        def run() -> None:
            try:
                fn()
            except Exception as exc:
                _log.warning("upstream.cleanup_failed", provider=self._provider, error=str(exc))

        self._pool.submit(run)

    def __enter__(self) -> UpstreamSession:
        return self

    def __exit__(self, *exc: object) -> None:
        self._pool.shutdown(wait=False)


def _answer[T](provider: str, future: concurrent.futures.Future[T], timeout: float) -> T:
    try:
        return future.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        _log.warning("upstream.timeout", provider=provider, timeout_seconds=timeout)
        raise UpstreamUnavailable(provider) from None
    except (ConnectionError, TimeoutError) as exc:
        _log.warning("upstream.unreachable", provider=provider, error=type(exc).__name__)
        raise UpstreamUnavailable(provider, timed_out=False) from None
