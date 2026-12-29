"""Safe text in a Pine script: names people typed never become code."""

from __future__ import annotations

import textwrap
import unicodedata

#: Characters in one comment line, after the ``// ``.
WIDTH = 88
MAX_TITLE = 100


def plain(text: str) -> str:
    """``text`` on one line. Every line break, tab, control and invisible
    formatting character (a text direction switch) becomes a space, so no
    name can end a comment or a string and start a line of code. An ``@``
    goes too, because Pine reads ``//@version`` as an instruction."""
    kept = [
        " " if unicodedata.category(c) in {"Cc", "Cf", "Cs", "Co", "Zl", "Zp"} else c
        for c in text.replace("@", " at ")
    ]
    return " ".join("".join(kept).split())


def string(text: str) -> str:
    """``text`` as a Pine string on one line."""
    escaped = plain(text).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def comment(text: str, *, first: str = "", rest: str = "") -> list[str]:
    """``text`` as ``//`` lines."""
    lines = textwrap.wrap(
        plain(text),
        width=WIDTH,
        initial_indent=first,
        subsequent_indent=rest,
        break_long_words=True,
        break_on_hyphens=False,
    )
    return [f"// {line}" for line in lines]


def number(value: float) -> str:
    """A number as Pine reads it. A big whole number stays a float: Pine's
    whole numbers end near nine quintillion."""
    value = float(value)
    if value.is_integer() and abs(value) < 1e9:
        return str(int(value))
    return repr(value).replace("e+", "e")
