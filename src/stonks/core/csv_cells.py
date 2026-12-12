"""CSV cells a spreadsheet will not run (REQ-API-LIST-10, OWASP CSV
injection).

A text cell that starts with ``=``, ``+``, ``-``, ``@``, a tab or a carriage
return is read as a formula by Excel, LibreOffice and Google Sheets. Every
CSV the app hands out passes its cells through :func:`escape_formula`,
which puts a ``'`` in front of such text. A plain number written as text
(``-12.50``, ``+3``) is left alone: a spreadsheet reads it as the number.
"""

from __future__ import annotations

import re
from typing import Any

FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
_PLAIN_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def escape_formula(value: Any) -> Any:
    """``value``, with ``'`` in front when it is text a spreadsheet would
    run. Anything that is not text is returned as it is."""
    if (
        isinstance(value, str)
        and value.startswith(FORMULA_STARTS)
        and not _PLAIN_NUMBER.fullmatch(value)
    ):
        return "'" + value
    return value
