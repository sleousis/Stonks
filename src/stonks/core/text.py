"""One line of text from a person or a file, safe to pass on.

Names, descriptions and CSV cells are untrusted (REQ-UNIV-OPEN-7). Control
characters can break a log line or a message apart. Direction overrides and
zero-width characters can make a name read as something it is not. They are
taken out where the text comes in and again where a notification goes out.
Escaping for HTML or a chat tool stays with the place that shows the text.
"""

from __future__ import annotations

import re
import unicodedata

#: C0 and C1 controls, line and paragraph separators, bidi overrides and
#: isolates, the zero-width space and the byte order mark. Joiners stay:
#: emoji and some scripts need them.
_HIDDEN = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\u200b\ufeff]")
_WS = re.compile(r"\s+")


def fold_search(text: str) -> str:
    """``text`` as people type it in a search box: no case, no accents and
    one sigma, so "μερισμα" finds "Μέρισμα" and "nestle" finds "Nestlé".
    The console folds the same way (``core/i18n/fold.ts``)."""
    if text.isascii():
        return text.lower()
    plain = unicodedata.normalize("NFD", text)
    bare = "".join(c for c in plain if not unicodedata.combining(c))
    return bare.lower().replace("ς", "σ")


def one_line(text: str) -> str:
    """``text`` on one line without control or hidden characters."""
    return _WS.sub(" ", _HIDDEN.sub(" ", str(text))).strip()


def capped(text: str, limit: int) -> str:
    """:func:`one_line` of ``text``, cut to ``limit`` characters."""
    flat = one_line(text)
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"
