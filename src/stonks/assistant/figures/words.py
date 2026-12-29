"""Folding text so one pattern reads English and Greek."""

from __future__ import annotations

import unicodedata
from functools import lru_cache


@lru_cache(maxsize=4096)
def _fold_char(ch: str) -> str:
    base = unicodedata.normalize("NFD", ch)[0]
    low = base.lower()
    if len(low) != 1:
        return base
    return "σ" if low == "ς" else low


def fold(text: str) -> str:
    """``text`` in lower case with no accents and one form of sigma. It keeps
    the length, so a position in the folded text is one in the original."""
    if text.isascii():
        return text.lower()
    return "".join(_fold_char(c) for c in text)


__all__ = ["fold"]
