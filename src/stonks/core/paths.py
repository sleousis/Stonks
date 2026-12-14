"""Stored file paths that work on Windows and Linux alike.

State rows keep paths to files under the data folder (strategy bundles,
model versions). Rows written on Windows may hold an absolute Windows path
(``C:\\Git\\Stonks\\data\\artifacts\\mom_1``) or a relative path with
backslashes. On Linux neither is usable as is: a backslash is part of a
file name there, and ``C:`` is not absolute. These helpers read either
spelling on either system, so a data folder can move between a Windows
install and a container. Standard library only.
"""

from __future__ import annotations

import re
from pathlib import Path

_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


def stored_parts(stored: str) -> list[str]:
    """The path's segments, split on both ``/`` and ``\\`` (``.`` and empty
    segments dropped)."""
    return [p for p in re.split(r"[\\/]+", stored) if p and p != "."]


def looks_absolute(stored: str) -> bool:
    """Whether ``stored`` is absolute on Windows or on Linux: a drive
    (``C:\\``), a UNC share (``\\\\server``) or a leading ``/``."""
    return bool(_DRIVE.match(stored)) or stored.startswith(("/", "\\"))


def resolve_stored_path(stored: str, base: Path) -> Path:
    """Where a stored path points now, under the folder ``base``.

    A relative path joins under ``base`` whatever its separators. An
    absolute path (from an older data folder, or from the other system) maps
    to its part after the last segment named like ``base`` (any case), when
    that exists under ``base``; else to its last segment under ``base``.

    An absolute path outside ``base`` is never returned, even when it
    exists (REQ-STRAT-SEC-9): a bundle holds models that are unpickled, so
    the state file must not be able to point at another folder. A missing
    bundle is reported where it should be. ``..`` segments are kept, so the
    code that loads a bundle still checks where the path ends
    (:func:`stonks.registry.artifact.trusted_bundle`)."""
    base = Path(base)
    parts = stored_parts(stored)
    if not parts:
        return base
    if not looks_absolute(stored):
        return base.joinpath(*parts)
    name = base.name.casefold()
    marks = [i for i, p in enumerate(parts) if p.casefold() == name]
    tail = parts[marks[-1] + 1 :] if marks else []
    if tail:
        mapped = base.joinpath(*tail)
        if mapped.exists():
            return mapped
    moved = base / parts[-1]
    if tail and not moved.is_dir():
        return base.joinpath(*tail)
    return moved
