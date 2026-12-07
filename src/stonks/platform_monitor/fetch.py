"""A small JSON GET over ``urllib`` (no third-party HTTP client, so the
monitor's install stays small)."""

from __future__ import annotations

import json
import urllib.request
from typing import Any

__all__ = ["MAX_BODY_BYTES", "get_json"]

MAX_BODY_BYTES = 4 * 1024 * 1024


def get_json(url: str, timeout: float, headers: dict[str, str] | None = None) -> Any:
    """GET ``url`` and parse the JSON body. Raises ``OSError`` (including
    ``urllib.error.URLError``) or ``ValueError``."""
    request = urllib.request.Request(url, headers={"Accept": "application/json", **(headers or {})})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read(MAX_BODY_BYTES)
    return json.loads(body.decode("utf-8"))
