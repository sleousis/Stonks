"""Make a ``TestClient`` send what the console sends with every POST: a
fresh ``Idempotency-Key`` (REQ-API-WRITE-2). The server refuses a console
POST (session cookie, no bearer token) without one."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient


def _add_key(request: Any) -> None:
    if request.method == "POST" and "idempotency-key" not in request.headers:
        request.headers["Idempotency-Key"] = uuid.uuid4().hex


def like_the_console(client: TestClient) -> TestClient:
    """Add the key hook once; returns ``client``."""
    hooks = client.event_hooks.setdefault("request", [])
    if _add_key not in hooks:
        hooks.append(_add_key)
    return client
