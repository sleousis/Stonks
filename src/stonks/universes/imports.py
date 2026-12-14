"""Limits for imported universe and index files (REQ-DATA-SEC-5).

Universe CSVs and index histories come from people, so they are treated as
data only: parsed with the ``csv`` and ``json`` modules, never evaluated,
and a cell that is not a ticker (a spreadsheet formula, markup) is refused. A
file over its limit is refused before it is parsed (the API checks the
same limits on the request body), and a malformed one fails with a plain
error that names the line.
"""

from __future__ import annotations

from pathlib import Path

#: The largest list-universe CSV, in characters (about 600k tickers).
MAX_LIST_CSV_CHARS = 10_000_000
#: The largest index history, CSV or JSON, in characters.
MAX_INDEX_HISTORY_CHARS = 20_000_000


def _megabytes(n: int) -> str:
    return f"{n / 1_000_000:g} MB"


def check_size(content: str, limit: int, what: str = "the file") -> None:
    """``ValueError`` when ``content`` is longer than ``limit``."""
    if len(content) > limit:
        raise ValueError(f"{what} is too large: the limit is {_megabytes(limit)}")


def read_import_file(path: Path, *, limit: int) -> str:
    """Read an import file as UTF-8 text, refusing one over ``limit``
    bytes before reading it."""
    size = path.stat().st_size
    if size > limit:
        raise ValueError(f"{path.name} is too large: the limit is {_megabytes(limit)}")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{path.name} is not UTF-8 text; save it as UTF-8 CSV") from None
