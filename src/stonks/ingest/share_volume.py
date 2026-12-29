"""Every bar enters the lake with its volume in the shares that traded.

The lake keeps one basis, ``as_traded``
(:data:`~stonks.core.corporate_actions.VolumeBasis`): close times volume is
then the money that traded, and a later split never restates a stored bar.
What each source sends, from its documents and recorded answers
(``tests/fixtures/eodhd/split_windows.json``):

- **EODHD, daily and bulk:** the close as traded, the volume in the shares of
  the moment of the fetch: multiplied before a split, divided before a
  reverse split (https://eodhd.com/help/methodology). A bar fetched after a
  split carries the split's ratio, and the same bar fetched before the split
  does not. :func:`volume_as_traded` divides it out.
- **EODHD, intraday:** as traded, prices and volume. The vendor never
  restates a published intraday bar for a later split.
- **Yahoo:** prices and volume both in today's shares. The adapter turns both
  back (``yahoo._unsplit``).
- **Live streams:** as traded.
- **Bars built from stored ones:** the basis of the bars they come from.

Which splits an answer already holds is read from the answer itself: the
vendor restates the adjusted close and the volume together, so a split counts
only when the adjusted closes show it (:func:`applied_splits`). On a split day
the vendor's split list can be ahead of its prices, and dividing then would
break a volume that was right. A split that is weeks old is in the prices by
then, so behind the last bar of an old window the list is believed: years of
dividends since would blur the step.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from itertools import groupby, pairwise

import numpy as np

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.clock import today as utc_today
from stonks.core.corporate_actions import Split
from stonks.features.price_adjustment import later_split_ratio
from stonks.ingest.adjustment import adj_ratio
from stonks.ingest.schemas import IntradayBar, RawPriceBar
from stonks.ingest.sources.base import DataSourceError

#: The smallest step of ``adj_close / close`` (in logs) that is looked up as a
#: split. It lies above most quarterly dividends and below a 2% stock
#: dividend, the smallest a vendor lists as a split.
SPLIT_STEP = 0.015
#: A move of the adjusted close no usual dividend explains: a fifth down, or
#: any real move up (a dividend only ever lowers it).
_LARGE_FALL = 0.8
_RISE = 1.02
#: The vendor's prices follow its split list within days. A split older than
#: this is in every answer.
_SETTLED = timedelta(days=30)


class VolumeBasisError(DataSourceError):
    """A source handed over bars whose volume is not as traded. They are
    refused: stored next to as-traded bars they would mix two units in one
    series, and nothing later could tell them apart."""


def refuse_other_basis[Bar: (RawPriceBar, IntradayBar)](rows: Iterable[Bar]) -> list[Bar]:
    """The ``rows``, or :class:`VolumeBasisError` when a volume is not as traded."""
    out = list(rows)
    for row in out:
        basis = getattr(row, "volume_basis", "as_traded")
        if basis != "as_traded":
            raise VolumeBasisError(
                f"{row.ticker}: the source sent {basis} volume, and the lake stores only"
                " volume as traded. The source has to convert it (ingest/share_volume.py)"
            )
    return out


def may_hold_split(rows: Sequence[RawPriceBar]) -> bool:
    """Whether a split may have happened after one of ``rows`` (one ticker's).

    ``adj_close / close`` steps at every dividend and split, and ends at 1. A
    quarterly dividend is a small step, so an answer with small steps only
    needs no question about splits. That saves a request for most tickers."""
    ratios = [adj_ratio(r.close, r.adj_close) for r in sorted(rows, key=lambda r: r.date)]
    if any(r is None for r in ratios):
        return bool(ratios)  # nothing to tell from
    logs = [math.log(r) for r in ratios if r is not None]
    return any(abs(b - a) > SPLIT_STEP for a, b in pairwise([*logs, 0.0]))


def unexplained_move(row: RawPriceBar, splits: Iterable[Split]) -> bool:
    """Whether the adjusted close of ``row`` moved by more than ``splits`` and
    a usual dividend explain, so a split is missing from the list."""
    ratio = adj_ratio(row.close, row.adj_close)
    if ratio is None:
        return False
    left = ratio * _later_ratio(row, applied_splits([row], splits))
    return left < _LARGE_FALL or left > _RISE


def applied_splits(
    rows: Sequence[RawPriceBar], splits: Iterable[Split], *, today: date | None = None
) -> list[Split]:
    """The ``splits`` (one ticker's) the answer ``rows`` is restated for.

    The adjusted close over the close falls to one part in ``ratio`` before a
    split the vendor applied, and stays where it is before one it did not. A
    split after the last row is believed once it is :data:`_SETTLED` by
    ``today``, the day of the fetch. A newer one is measured against 1, the
    value of a bar nothing happened to since. Without closes to compare the
    split list is believed."""
    ordered = sorted(rows, key=lambda r: r.date)
    if not ordered:
        return []
    days = [r.date for r in ordered]
    stamps = np.array(days, dtype="datetime64[D]")
    ratios = [adj_ratio(r.close, r.adj_close) for r in ordered]
    known = sorted((s for s in splits if s.ex_date > days[0]), key=lambda s: s.ex_date)
    settled_by = (today or utc_today(SYSTEM_CLOCK)) - _SETTLED

    def first_bar(split: Split) -> int:
        return int(np.searchsorted(stamps, np.datetime64(split.ex_date, "D")))

    out: list[Split] = []
    for index, group in groupby(known, key=first_bar):
        members = list(group)
        before, after = ratios[index - 1], ratios[index] if index < len(days) else 1.0
        if index == len(days):
            settled = [s for s in members if s.ex_date <= settled_by]
            out.extend(settled)
            members = members[len(settled) :]
            after = 1 / math.prod(s.ratio for s in settled)
        if members and (before is None or after is None or _shows(before / after, members)):
            out.extend(members)
    return out


def volume_as_traded(
    rows: Sequence[RawPriceBar], splits: Iterable[Split], *, today: date | None = None
) -> list[RawPriceBar]:
    """One ticker's ``rows``, fetched ``today``, with their volume in the
    shares that traded and labelled so. Rows that already are stay untouched."""
    held = applied_splits(rows, splits, today=today)
    ratios = later_split_ratio([r.date for r in rows], held)
    return [_restated(row, float(ratio)) for row, ratio in zip(rows, ratios, strict=True)]


def _restated(row: RawPriceBar, ratio: float) -> RawPriceBar:
    if row.volume_basis == "as_traded":
        return row
    volume = row.volume
    if volume is not None and ratio != 1.0:
        volume = round(volume / ratio)
    return row.model_copy(update={"volume": volume, "volume_basis": "as_traded"})


def _later_ratio(row: RawPriceBar, splits: Iterable[Split]) -> float:
    return float(later_split_ratio([row.date], splits)[0])


def _shows(step: float, splits: Sequence[Split]) -> bool:
    """Whether the adjusted close's ``step`` across the ex-date is nearer to
    the splits' own than to no move at all."""
    expected = -sum(math.log(s.ratio) for s in splits)
    moved = math.log(step)
    return abs(moved - expected) < abs(moved)


def split_events(ticker: str, pairs: Iterable[tuple[date, float]], *, today: date) -> list[Split]:
    """``(ex-date, ratio)`` pairs as splits that happened by ``today``."""
    return [Split(ticker, day, ratio) for day, ratio in pairs if ratio > 0 and day <= today]
