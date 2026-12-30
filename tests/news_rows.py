"""News rows for tests that care about a few fields only."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd

_BLANK: dict[str, Any] = {
    "url": None,
    "source_name": None,
    "content": None,
    "sentiment": None,
    "sentiment_pos": None,
    "sentiment_neg": None,
    "sentiment_neu": None,
}


def news_frame(rows: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """``rows`` (at least ``ticker``, ``published_at`` in naive UTC and
    ``title``) with every other column of ``news`` filled in."""
    return pd.DataFrame([{**_BLANK, "symbols": [], "tags": [], **row} for row in rows])
