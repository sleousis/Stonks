"""Who made a registered strategy and with what code (REQ-STRAT-REG-16,
REQ-STRAT-REG-17, SR 11-7 model ownership, FINRA 15-09).

``created_by`` is a user id, or a source when no person is on record:
``lab`` (a lab run), ``studio`` (a Studio draft), ``starter`` (the starter
set) or ``system`` (the shell or a script). A source may later become the
person behind it, once (the owner of the lab job or the draft). A person or
``starter`` never changes; a database trigger holds that.

The code identity is written once at registration. A strategy of the
``stonks`` package records the git sha and the package source hash: the lab
run's own manifest when there is one (the code that fitted it), else the
code running now. A code strategy from the Studio records the sha256 of its
file, the exact code it runs in the sandbox.
"""

from __future__ import annotations

import functools
import hashlib
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

__all__ = [
    "CREATOR_SOURCES",
    "USER_CODE_NAMESPACE",
    "code_identity",
    "creator_for",
    "is_source",
]

#: The creators that name a source, not a person.
CREATOR_SOURCES: tuple[str, ...] = ("lab", "studio", "starter", "system")

#: Sources a person may later replace (the owner of the job or the draft).
REFINABLE_SOURCES: tuple[str, ...] = ("lab", "studio", "system")

#: The module namespace of registered code strategies
#: (:mod:`stonks.app.user_strategies`).
USER_CODE_NAMESPACE = "stonks_user_strategies"


def is_source(created_by: str | None) -> bool:
    return created_by in CREATOR_SOURCES


def creator_for(actor: str | None) -> str:
    """The creator a registration without one records: the person behind a
    ``user:`` actor, ``lab`` for the lab, else ``system``."""
    text = (actor or "").strip()
    if text.startswith("user:") and len(text) > len("user:"):
        return text.removeprefix("user:")
    if text in CREATOR_SOURCES:
        return text
    return "system"


def code_identity(class_path: str, meta: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The code a strategy is registered with. Never raises: a part that
    cannot be read is ``None``."""
    module = class_path.split(":", 1)[0]
    if module == USER_CODE_NAMESPACE or module.startswith(USER_CODE_NAMESPACE + "."):
        loaded = sys.modules.get(module)
        return {"kind": "user_code", "code_sha256": _file_sha256(getattr(loaded, "__file__", None))}
    manifest = (meta or {}).get("manifest")
    if isinstance(manifest, Mapping) and (manifest.get("git_sha") or manifest.get("source_hash")):
        return {
            "kind": "package",
            "git_sha": manifest.get("git_sha"),
            "source_hash": manifest.get("source_hash"),
            "recorded_from": "lab_run",
        }
    return {"kind": "package", **_running_code(), "recorded_from": "registration"}


@functools.cache
def _running_code() -> dict[str, Any]:
    """The git sha and package source hash of this process, read once: the
    code a process runs does not change under it."""
    try:
        from stonks.lab.manifest import git_info

        sha = git_info().get("git_sha")
    except Exception:
        sha = None
    try:
        from stonks.code_identity import source_hash

        source: str | None = source_hash()
    except Exception:
        source = None
    return {"git_sha": sha, "source_hash": source}


def _file_sha256(file: str | None) -> str | None:
    if not file:
        return None
    try:
        data = Path(file).read_bytes()
    except OSError:
        return None
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()
