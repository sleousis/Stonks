"""Keeping chat content out of logs, traces and error details (CHAT-PRIV-5).

- :func:`redact_event` is a structlog processor: it drops the values of
  keys that carry content (text, prompts, tool payloads, images) and any
  long or base64-looking value.
- :func:`scrub` cleans a free text (an error message) the same way and
  removes the configured API key.
- :func:`arguments_hash` is what traces and the audit keep of tool
  arguments.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import MutableMapping
from typing import Any

#: Keys whose values are content, never logged.
CONTENT_KEYS: frozenset[str] = frozenset(
    {
        "text",
        "content",
        "delta",
        "arguments",
        "source_code",
        "result",
        "body",
        "prompt",
        "messages",
        "image",
        "images",
        "frames",
        "reasoning",
        "answer",
        "instructions",
    }
)
MAX_VALUE_CHARS = 512
_BASE64 = re.compile(r"[A-Za-z0-9+/=]{200,}")


def _api_key() -> str | None:
    key = os.environ.get("STONKS_ASSISTANT_API_KEY", "").strip()
    return key or None


def scrub(text: str) -> str:
    key = _api_key()
    if key:
        text = text.replace(key, "***")
    text = _BASE64.sub("[base64]", text)
    if len(text) > MAX_VALUE_CHARS:
        text = text[:MAX_VALUE_CHARS] + "...[cut]"
    return text


def _clean(key: str, value: Any) -> Any:
    if key in CONTENT_KEYS:
        return "[redacted]"
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        return {k: _clean(str(k), v) for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, (list, tuple)):
        return [_clean("", v) for v in value]  # pyright: ignore[reportUnknownVariableType]
    return value


def redact_event(_logger: Any, _method: str, event_dict: MutableMapping[str, Any]) -> Any:
    """structlog processor: strip chat content from every log line."""
    for key in list(event_dict.keys()):
        if key == "event":
            continue
        event_dict[key] = _clean(key, event_dict[key])
    return event_dict


def arguments_hash(arguments: Any) -> str:
    """SHA-256 of the canonical JSON of a tool call's arguments."""
    canonical = json.dumps(arguments, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
