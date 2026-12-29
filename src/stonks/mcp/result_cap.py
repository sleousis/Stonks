"""Cap every MCP tool result at 50 rows or 64 KB (REQ-API-MCP-23).

One call must never flood the model's context. A result with a longer
list keeps its first 50 rows (fewer when the rows are wide), or its last 50
when it is a time series that ends with the newest row
(:mod:`stonks.mcp.series_order`), and gains a ``truncated`` note: how many
rows came back, how many there were, and the input that fetches the rest
(``offset`` for a tool that pages, ``end`` for a series that takes one,
otherwise "narrow the request"). A single value over 64 KB becomes a text
preview.

The cap wraps each registered tool's function, so it holds for every tool
module, for ``stonks mcp``, the remote server and the in-app assistant
(they all use :func:`stonks.mcp.server.build_server`).
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable, Collection
from typing import Any

from anyio import to_thread
from mcp.server import MCPServer

from stonks.mcp.series_order import keep_rows, newest_last

#: Rows kept from any one list in a result.
MAX_ROWS = 50
#: Bytes of JSON a result may take.
MAX_BYTES = 64 * 1024
#: Room kept for the note itself when a value is cut to a preview.
_NOTE_ROOM = 1024
_CAP_TEXT = f"{MAX_ROWS} rows or {MAX_BYTES // 1024} KB"
_MARK = "__stonks_result_cap__"
#: Inputs that end a series earlier, so older rows come back.
_END_INPUTS = ("end", "until")


def _size(value: Any) -> int:
    return len(json.dumps(value, default=str).encode())


def _lists(value: dict[str, Any]) -> list[str]:
    return [k for k, v in value.items() if isinstance(v, list)]


def _note(*, kept: int, rows: int, offset: int | None, pages: bool) -> dict[str, Any]:
    note: dict[str, Any] = {"returned": kept, "rows": rows}
    if pages:
        nxt = (offset or 0) + kept
        note["next_offset"] = nxt
        note["note"] = (
            f"Showing {kept} of {rows} rows (results are capped at {_CAP_TEXT}). "
            f"Call again with offset={nxt} for more."
        )
    else:
        note["note"] = (
            f"Showing {kept} of {rows} rows (results are capped at {_CAP_TEXT}). "
            "Narrow the request (filters, dates or limit) to see the rest."
        )
    return note


def _newest_note(
    *, kept: int, rows: int, end_input: str | None, more_stored: bool
) -> dict[str, Any]:
    """The note on a cut time series. ``more_stored``: the API said it held
    back even older rows, so ``rows`` is not all there is."""
    text = f"Showing the newest {kept} of {rows} rows (results are capped at {_CAP_TEXT})."
    if more_stored:
        text += " Stonks holds even older rows."
    if end_input is not None:
        text += f" Set `{end_input}` to an earlier day to see older rows."
    else:
        text += " Older rows are left out."
    return {"returned": kept, "rows": rows, "note": text}


def _preview(value: Any) -> dict[str, Any]:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    raw = text.encode()
    budget = MAX_BYTES - _NOTE_ROOM
    cut = raw[:budget].decode(errors="ignore")
    # JSON escaping can grow the text; shrink until the whole result fits.
    while cut and _size(cut) > budget:
        cut = cut[: int(len(cut) * 0.9)]
    return {
        "truncated": {
            "bytes": len(raw),
            "note": f"The result is {len(raw) // 1024} KB, over the {MAX_BYTES // 1024} KB "
            "cap; this is its start. Ask for a narrower result to see the rest.",
        },
        "preview": cut,
    }


def cap_result(
    value: Any,
    *,
    offset: int | None,
    pages: bool,
    newest: Collection[str] = (),
    end_input: str | None = None,
) -> Any:
    """``value`` cut to :data:`MAX_ROWS` rows and :data:`MAX_BYTES` bytes.

    ``offset`` is the offset the caller asked for and ``pages`` whether the
    tool takes an ``offset`` input. ``newest`` names the lists that run oldest
    first: they keep their last rows, unless the tool pages, where the next
    page starts after the first rows. ``end_input`` is the input that ends
    such a series earlier. A result under the cap is returned as is."""
    if pages:
        newest = ()
    if isinstance(value, list):
        if len(value) <= MAX_ROWS and _size(value) <= MAX_BYTES:
            return value
        value = {"items": value}
    if not isinstance(value, dict):
        if value is None or _size(value) <= MAX_BYTES:
            return value
        return _preview(value)
    keys = _lists(value)
    if not keys and _size(value) <= MAX_BYTES:
        return value
    rows = {k: len(value[k]) for k in keys}
    out = dict(value)
    for k in keys:
        out[k] = keep_rows(value[k], MAX_ROWS, newest=k in newest)
    # Halve the longest list until the result fits (wide rows).
    while _size(out) > MAX_BYTES:
        longest = max(keys, key=lambda k: len(out[k]), default=None)
        if longest is None or len(out[longest]) <= 1:
            return _preview(value)
        out[longest] = keep_rows(out[longest], len(out[longest]) // 2, newest=longest in newest)
    cut = [k for k in keys if len(out[k]) < rows[k]]
    if not cut:
        return value
    main = max(cut, key=lambda k: rows[k])
    if main in newest:
        out["truncated"] = _newest_note(
            kept=len(out[main]),
            rows=rows[main],
            end_input=end_input,
            more_stored=value.get("truncated") is True,
        )
    else:
        out["truncated"] = _note(kept=len(out[main]), rows=rows[main], offset=offset, pages=pages)
    if len(cut) > 1:
        out["truncated"]["fields"] = cut
    return out


def _capped(
    fn: Callable[..., Any],
    *,
    is_async: bool,
    pages: bool,
    newest: tuple[str, ...],
    end_input: str | None,
) -> Callable[..., Any]:
    @functools.wraps(fn)
    async def tool(**kwargs: Any) -> Any:
        if is_async:
            result = await fn(**kwargs)
        else:
            result = await to_thread.run_sync(functools.partial(fn, **kwargs))
        offset = kwargs.get("offset")
        return cap_result(
            result,
            offset=offset if isinstance(offset, int) else None,
            pages=pages,
            newest=newest,
            end_input=end_input,
        )

    setattr(tool, _MARK, True)
    return tool


def install_result_cap(server: MCPServer) -> None:
    """Wrap every tool registered on ``server`` (call after registering)."""
    for tool in server._tool_manager.list_tools():
        if getattr(tool.fn, _MARK, False):
            continue
        inputs = tool.parameters.get("properties") or {}
        tool.fn = _capped(
            tool.fn,
            is_async=tool.is_async,
            pages="offset" in inputs,
            newest=newest_last(tool.name),
            end_input=next((name for name in _END_INPUTS if name in inputs), None),
        )
        tool.is_async = True
