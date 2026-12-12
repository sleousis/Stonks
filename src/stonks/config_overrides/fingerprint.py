"""A fingerprint of the effective settings (REQ-ACCT-SET-7).

Every tick run stores the SHA-256 of the settings it ran with (the TOML
base with the console overrides laid on top) beside the override values,
so a past decision can be explained with the settings of its time. Secret
fields dump masked, so the hash never depends on a key or a password.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Mapping, Set
from typing import Any

from pydantic import BaseModel


def settings_fingerprint(settings: Any) -> str:
    """The hex SHA-256 of ``settings`` (a pydantic model, a dataclass or
    plain data), stable across processes: keys and sets are sorted."""
    payload = json.dumps(_plain(settings), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _plain(value: Any) -> Any:
    if isinstance(value, BaseModel):
        # Python mode keeps sets, so they get sorted below. Their own order
        # changes between processes. Secrets print masked through ``str``.
        return _plain(value.model_dump())
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, Set):
        return sorted((_plain(v) for v in value), key=repr)
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value
