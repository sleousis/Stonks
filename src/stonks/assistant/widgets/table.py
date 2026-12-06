"""Any list result as a table (the fallback), at most ``rows`` rows (CHAT-GENUI-5)."""

from __future__ import annotations

from typing import Any

from stonks.assistant.widgets._base import Shaped, markdown_table, rows_of

KIND = "table"
TOOLS: tuple[str, ...] = ()
ORDER = 60
MAX_COLUMNS = 8


def _cell(value: Any) -> Any:
    if value is None or isinstance(value, (int, float, str, bool)):
        return value
    return str(value)


def shape(tool: str, arguments: dict[str, Any], result: Any, rows: int) -> Shaped | None:
    items = rows_of(result)
    if not items:
        return None
    columns: list[str] = []
    for item in items[:rows]:
        for key, value in item.items():
            if key not in columns and not isinstance(value, (dict, list)):
                columns.append(key)
    columns = columns[:MAX_COLUMNS]
    if not columns:
        return None
    shown = items[:rows]
    table_rows = [[_cell(i.get(c)) for c in columns] for i in shown]
    numeric = [
        n
        for n, c in enumerate(columns)
        if all(
            isinstance(r[n], (int, float)) and not isinstance(r[n], bool)
            for r in table_rows
            if r[n] is not None
        )
        and any(r[n] is not None for r in table_rows)
    ]
    mode = None
    if isinstance(result, dict):
        stamp = str(result.get("mode") or result.get("stamp") or "").upper()
        mode = stamp if stamp in ("PAPER", "LIVE") else None
    return Shaped(
        data={"columns": columns, "rows": table_rows, "numeric": numeric},
        markdown=markdown_table(columns, table_rows),
        total_rows=len(items),
        shown_rows=len(shown),
        mode=mode,
    )
