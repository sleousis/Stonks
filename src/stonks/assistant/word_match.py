"""Find words in chat messages without their accents (REQ-QUAL-I18N-10).

SQLite's full text index drops the accents of Latin letters but keeps the
Greek ones, so "μερισμα" never finds "μέρισμα" there. A search that is not
plain ASCII is matched here instead, on the person's own messages. A hit is cut and
marked the way the index's ``snippet()`` does it.
"""

from __future__ import annotations

import re

from stonks.core.text import fold_search

#: A word with its combining accents, so decomposed text stays in one piece.
_WORD = re.compile("[\\w\u0300-\u036f]+")
#: Words in a snippet, and how many of them come before the hit.
_SHOWN, _BEFORE = 12, 4


def search_words(query: str) -> list[str]:
    """The folded words of a search, the first eight."""
    return [fold_search(w) for w in _WORD.findall(query)][:8]


def snippet(content: str, words: list[str]) -> str | None:
    """A few words around the first hit, the hit between ``\\x02`` and
    ``\\x03``. None unless every one of ``words`` starts a word of ``content``."""
    found = list(_WORD.finditer(content))
    folded = [fold_search(m.group()) for m in found]
    if not words or not all(any(f.startswith(w) for f in folded) for w in words):
        return None
    hit = next(i for i, f in enumerate(folded) if f.startswith(tuple(words)))
    first = max(0, hit - _BEFORE)
    last = min(len(found), first + _SHOWN) - 1
    start = found[first].start() if first else 0
    end = found[last].end() if last < len(found) - 1 else len(content)
    a, b = found[hit].span()
    return (
        f"{'...' if first else ''}{content[start:a]}\x02{content[a:b]}\x03{content[b:end]}"
        f"{'...' if end < len(content) else ''}"
    )
