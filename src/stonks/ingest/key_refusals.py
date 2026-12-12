"""Data keys a vendor refused, so ``GET /api/sources`` reports the source not
configured until the key changes (REQ-DATA-SRC-13).

The pipeline records a refusal when a run ends on
:class:`~stonks.ingest.sources.base.KeyRefusedError`. Each refusal is kept
with the fingerprint of the refused key (a short hash, never the key), so a
new key reads as configured again at once. The record lives in the app's
process: a restart forgets it, and the next run with the same refused key
records it again.
"""

from __future__ import annotations

import hashlib
import threading

#: The plain sentence a run with a refused or missing key ends with.
KEY_REFUSED_MESSAGE = "The data key is missing or was refused."

_lock = threading.Lock()
_refused: dict[str, str | None] = {}


def key_fingerprint(key: str) -> str:
    """A short, one-way name for ``key`` (the first 16 hex digits of its
    SHA-256)."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def record_refusal(source_id: str, fingerprint: str | None) -> None:
    """Remember that ``source_id`` refused the key named by ``fingerprint``."""
    with _lock:
        _refused[source_id] = fingerprint


def is_refused(source_id: str, fingerprint: str | None) -> bool:
    """Whether ``source_id`` refused this very key (a changed key is not)."""
    with _lock:
        return source_id in _refused and _refused[source_id] == fingerprint


def forget_refusal(source_id: str) -> None:
    """The source answered again (a run stored data): forget its refusal."""
    with _lock:
        _refused.pop(source_id, None)


def clear_refusals() -> None:
    """Forget every refusal (tests)."""
    with _lock:
        _refused.clear()
