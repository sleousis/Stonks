"""Short plain summaries of a tool call for the live chat (design section 6.3).

The tool row reads "Read prices  AAPL.US, MSFT.US · 1y daily" while it runs
and "252 rows" when it ends; the status line reads "Pulling prices for
AAPL.US, MSFT.US". Every summary is plain text of at most 80 characters.

A tool gets its own wording with one module here named after the tool (for
example ``get_bars.py``). The module may define any of:

- ``VERB``: the start of the status line ("Pulling prices for");
- ``summarize_args(args) -> str``;
- ``summarize_result(result) -> str``.

Modules are discovered, so a new one needs no central list. A tool with no
module, or a summarizer that fails, gets the defaults: up to three scalar
argument values, and a count of rows or fields for the result.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any

from stonks.logging import get_logger

_log = get_logger("stonks.assistant.tool_summaries")

MAX_CHARS = 80
SEP = " · "
#: Arguments that say nothing to the person.
SKIPPED_ARGS = frozenset(
    {"reason", "retry_key", "confirm", "poll_seconds", "timeout_seconds", "limit", "cursor"}
)
#: Keys whose list is the result's rows.
ROW_KEYS = ("rows", "items", "bars", "positions", "results", "matches", "data")


@dataclass(frozen=True)
class Summarizer:
    verb: str | None = None
    args: Callable[[Mapping[str, Any]], str] | None = None
    result: Callable[[Any], str] | None = None


def clip(text: str, limit: int = MAX_CHARS) -> str:
    """One line of at most ``limit`` characters."""
    line = " ".join(str(text).split())
    if len(line) <= limit:
        return line
    return line[: limit - 3].rstrip() + "..."


def _scalar(value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list, tuple)):
        return None
    if isinstance(value, bool):
        return "yes" if value else "no"
    text = str(value).strip()
    return text or None


def default_args(args: Mapping[str, Any]) -> str:
    """Up to three argument values: scalars as they are, a list of scalars
    joined with commas (three at most, then how many more)."""
    parts: list[str] = []
    for key, value in args.items():
        if key in SKIPPED_ARGS or key.startswith("_"):
            continue
        if isinstance(value, (list, tuple)):
            items = [s for s in (_scalar(v) for v in value) if s]  # pyright: ignore[reportUnknownVariableType]
            if not items:
                continue
            text = ", ".join(items[:3])
            if len(items) > 3:
                text += f" +{len(items) - 3}"
            parts.append(text)
        else:
            text = _scalar(value)
            if text:
                parts.append(text)
        if len(parts) == 3:
            break
    return SEP.join(parts)


def count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def default_result(result: Any) -> str:
    """Rows or fields counted, or the first line of a text."""
    if result is None:
        return ""
    if isinstance(result, list):
        return count(len(result), "row")  # pyright: ignore[reportUnknownArgumentType]
    if isinstance(result, dict):
        for key in ROW_KEYS:
            rows = result.get(key)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            if isinstance(rows, list):
                return count(len(rows), "row")  # pyright: ignore[reportUnknownArgumentType]
        return count(len(result), "field")  # pyright: ignore[reportUnknownArgumentType]
    return str(result).strip().splitlines()[0] if str(result).strip() else ""


@cache
def _registry() -> dict[str, Summarizer]:
    out: dict[str, Summarizer] = {}
    for info in pkgutil.iter_modules(__path__):
        name = info.name
        if name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{__name__}.{name}")
        except Exception as exc:  # one broken module never stops the chat
            _log.warning("assistant.summary_module_failed", tool=name, error=type(exc).__name__)
            continue
        out[name] = Summarizer(
            verb=getattr(module, "VERB", None),
            args=getattr(module, "summarize_args", None),
            result=getattr(module, "summarize_result", None),
        )
    return out


def known() -> frozenset[str]:
    """The tools with their own summary module."""
    return frozenset(_registry())


def args_summary(tool: str, args: Mapping[str, Any]) -> str:
    entry = _registry().get(tool)
    if entry is not None and entry.args is not None:
        try:
            return clip(entry.args(args))
        except Exception as exc:
            _log.warning("assistant.summary_failed", tool=tool, error=type(exc).__name__)
    return clip(default_args(args))


def result_summary(tool: str, result: Any) -> str:
    entry = _registry().get(tool)
    if entry is not None and entry.result is not None:
        try:
            return clip(entry.result(result))
        except Exception as exc:
            _log.warning("assistant.summary_failed", tool=tool, error=type(exc).__name__)
    return clip(default_result(result))


def status_label(tool: str, label: str, args_text: str) -> str:
    """The spinner's sentence: the tool's verb and its arguments
    ("Pulling prices for AAPL.US"), or its label and arguments."""
    entry = _registry().get(tool)
    if entry is not None and entry.verb:
        return clip(f"{entry.verb} {args_text}".strip() if args_text else entry.verb)
    return clip(f"{label}{SEP}{args_text}" if args_text else label)
