"""Drain participants, one module per block (docs/design/auto-deploy.md
section 12.4). A module exposes ``build(services)`` returning a
:class:`stonks.app.drain.Participant`, or ``None`` when the block does not
run in this process. A new block is one new module; nothing else changes."""

from __future__ import annotations

import importlib
from typing import Any

from stonks.core.discovery import public_module_names

__all__ = ["build_participants", "participant_names"]


def participant_names() -> list[str]:
    return sorted(public_module_names(__name__, skip=()))


def build_participants(services: Any) -> list[Any]:
    out: list[Any] = []
    for name in participant_names():
        module = importlib.import_module(f"{__name__}.{name}")
        part = module.build(services)
        if part is not None:
            out.append(part)
    return out
