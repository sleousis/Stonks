"""Headlines as plain text, one line per story.

A headline is outside text. It is shown and read aloud exactly as text, so
nothing in it is markup, control characters and text direction overrides are
dropped, and its link is kept only when it is a plain ``https`` address.
"""

from __future__ import annotations

import hashlib
import html
import unicodedata
from collections import Counter
from collections.abc import Sequence
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from stonks.app.serialize import UtcDatetime
from stonks.calendars.models import NewsItem

#: The longest headline kept. A source that sends an article body as a title
#: must not fill the page.
MAX_TITLE = 300
#: Unicode categories a headline never needs: control, format (zero width and
#: direction marks), surrogate, private use and unassigned.
_DROPPED = frozenset({"Cc", "Cf", "Cs", "Co", "Cn"})


class Headline(BaseModel):
    id: str = Field(description="The same story keeps its id between reads.")
    title: str
    source_name: str | None = None
    published_at: UtcDatetime
    url: str | None = Field(default=None, description="An https link, else null.")
    tickers: list[str] = Field(description="The followed instruments it was filed under.")


def plain(text: str, limit: int = MAX_TITLE) -> str:
    """``text`` on one line without invisible characters, at most ``limit``
    long. Entities are decoded, tags stay visible as the characters they are."""
    kept = "".join(
        " " if ch.isspace() else ch
        for ch in html.unescape(text)
        if ch.isspace() or unicodedata.category(ch) not in _DROPPED
    )
    line = " ".join(kept.split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "\u2026"


def https_link(url: str | None) -> str | None:
    """``url`` when it is an ``https`` address with a host and no sign-in part."""
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
        if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc:
            return None
    except ValueError:
        return None
    return url.strip()


def headlines(items: Sequence[NewsItem], *, limit: int, per_ticker: int) -> list[Headline]:
    """The newest stories first, at most ``limit``. A story filed under
    several instruments, or sent twice, is one line. Each instrument gets
    ``per_ticker`` stories before the busiest ones fill what is left."""
    stories: dict[str, Headline] = {}
    by_link: dict[str, str] = {}
    for item in sorted(items, key=lambda n: n.published_at, reverse=True):
        title = plain(item.title)
        if not title:
            continue
        key = title.casefold()
        link = (item.url or "").strip()
        key = by_link.get(link, key) if link else key
        known = stories.get(key)
        if known is not None:
            if item.ticker not in known.tickers:
                known.tickers.append(item.ticker)
            continue
        if link:
            by_link[link] = key
        stories[key] = Headline(
            id=hashlib.sha256(key.encode()).hexdigest()[:16],
            title=title,
            source_name=plain(item.source_name or "", 80) or None,
            published_at=item.published_at,
            url=https_link(item.url),
            tickers=[item.ticker],
        )
    seats: Counter[str] = Counter()
    first: list[Headline] = []
    rest: list[Headline] = []
    for story in stories.values():
        owner = story.tickers[0]
        (first if seats[owner] < per_ticker else rest).append(story)
        seats[owner] += 1
    picked = [*first, *rest][:limit]
    return sorted(picked, key=lambda h: h.published_at, reverse=True)
