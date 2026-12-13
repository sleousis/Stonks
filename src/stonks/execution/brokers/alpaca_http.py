"""A time limit on every alpaca-py request (REQ-PORT-TICK-10, P49).

alpaca-py sends its requests through a ``requests`` session and sets no
timeout, so a connection that never answers would hold the caller for
ever. The session's adapter is the one place every request passes, so the
limit lives there. A request past it raises ``requests.Timeout``, which the
adapters already treat like a lost connection.
"""

from __future__ import annotations

from typing import Any

from requests.adapters import HTTPAdapter

#: Seconds to connect, and between two answers of the server.
DEFAULT_TIMEOUT_SECONDS = 20.0


class TimeoutAdapter(HTTPAdapter):
    """Sends with ``timeout`` when the request names none."""

    def __init__(self, timeout: float) -> None:
        self.timeout = timeout
        super().__init__()

    def send(self, request: Any, *args: Any, **kwargs: Any) -> Any:  # pyright: ignore[reportIncompatibleMethodOverride]
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = self.timeout
        return super().send(request, *args, **kwargs)


def bound_requests(client: Any, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> Any:
    """``client`` (an alpaca-py REST client) with every request bounded."""
    session = client._session
    for prefix in ("https://", "http://"):
        session.mount(prefix, TimeoutAdapter(timeout))
    return client
