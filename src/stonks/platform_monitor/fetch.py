"""A small JSON GET over ``urllib`` (no third-party HTTP client, so the
monitor's install stays small)."""

from __future__ import annotations

import json
import urllib.request
from email.utils import parsedate_to_datetime
from typing import Any

__all__ = ["MAX_BODY_BYTES", "get_json", "get_json_with_date"]

MAX_BODY_BYTES = 4 * 1024 * 1024


def get_json_with_date(
    url: str, timeout: float, headers: dict[str, str] | None = None
) -> tuple[Any, float | None]:
    """GET ``url``: the parsed JSON body and the answer's ``Date`` header as
    epoch seconds (``None`` when absent). Raises ``OSError`` (including
    ``urllib.error.URLError``) or ``ValueError``."""
    request = urllib.request.Request(url, headers={"Accept": "application/json", **(headers or {})})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read(MAX_BODY_BYTES)
        date = response.headers.get("Date")
    stamp: float | None = None
    if date:
        try:
            stamp = parsedate_to_datetime(date).timestamp()
        except (TypeError, ValueError):
            stamp = None
    return json.loads(body.decode("utf-8")), stamp


def get_json(url: str, timeout: float, headers: dict[str, str] | None = None) -> Any:
    """GET ``url`` and parse the JSON body."""
    return get_json_with_date(url, timeout, headers)[0]
