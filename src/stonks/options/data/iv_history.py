"""Daily at-the-money implied vol history (REQ-ADV-OPTDATA-10).

After each option ingest, every quote day it stored is reduced to one
at-the-money implied vol per expiry bucket (30, 60, 90 and 180 days to
expiry) read off that day's volatility surface, and stored in
``option_iv_history`` (migration 040). IV rank and IV percentile then read
only the rows dated on or before the decision day (P12), and a day of real
quotes is never ranked against days of generated chains:

- IV rank: where today's vol sits between the lookback's low (0) and high
  (100);
- IV percentile: the share of the lookback's days with a lower vol.

Both need ``MIN_HISTORY_DAYS`` days of history, else they are ``None``.
A bucket outside the day's listed expiries is only filled when the nearest
listed expiry is within ``MAX_BUCKET_GAP_DAYS`` of it: the surface is never
stretched far past what was quoted.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING

import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.options.chain import ChainSnapshot
from stonks.options.data.evidence import SYNTHETIC_SOURCE
from stonks.options.store import OptionStore, _day
from stonks.options.surface import surface_from_chain
from stonks.store.duck import registered

if TYPE_CHECKING:  # pragma: no cover
    from stonks.options.market import PricingMarket
    from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.options.data.iv_history")

#: Days to expiry of the stored buckets.
BUCKETS: tuple[int, ...] = (30, 60, 90, 180)
#: How far a bucket may sit outside the listed expiries and still be filled.
MAX_BUCKET_GAP_DAYS = 7
#: Days of history IV rank and IV percentile need.
MIN_HISTORY_DAYS = 20
#: The lookback IV rank and IV percentile use unless asked otherwise.
DEFAULT_LOOKBACK_DAYS = 365


def atm_ivs(chain: ChainSnapshot, *, market: PricingMarket | None = None) -> dict[int, float]:
    """The day's at-the-money vol per bucket (an empty dict without a surface)."""
    surface = surface_from_chain(chain, market=market)
    if surface is None:
        return {}
    times = surface.times
    gap = MAX_BUCKET_GAP_DAYS / 365.0
    out: dict[int, float] = {}
    for bucket in BUCKETS:
        t = bucket / 365.0
        if t < times[0] - gap or t > times[-1] + gap:
            continue
        vol = surface.vol(t, 0.0)
        if vol > 0:
            out[bucket] = vol
    return out


@dataclass(frozen=True)
class IvStats:
    underlying: str
    bucket_days: int
    #: The last history day on or before the day asked for.
    as_of: date
    iv: float
    #: Days of history in the lookback (today included).
    days: int
    lookback_days: int
    #: 0 to 100; ``None`` with fewer than ``MIN_HISTORY_DAYS`` days.
    rank: float | None
    percentile: float | None
    low: float
    high: float


def iv_rank_percentile(history: Iterable[float], current: float) -> tuple[float, float]:
    """IV rank and IV percentile (0 to 100) of ``current`` in ``history``
    (which includes it)."""
    values = list(history)
    low, high = min(values), max(values)
    rank = 0.0 if high <= low else 100.0 * (current - low) / (high - low)
    below = sum(1 for v in values if v < current)
    return rank, 100.0 * below / len(values)


def _generated(sources: str) -> bool:
    """Whether a row's chain (its sources, comma separated) held generated quotes."""
    return SYNTHETIC_SOURCE in sources.split(",")


class IvHistoryStore:
    """Reads and writes ``option_iv_history`` on an open lake."""

    def __init__(self, lake: DuckDBLake) -> None:
        self._lake = lake

    def upsert(self, underlying: str, as_of: date, points: Mapping[int, float], source: str) -> int:
        if not points:
            return 0
        now = SYSTEM_CLOCK.now().replace(tzinfo=None)
        frame = pd.DataFrame(
            [
                {
                    "underlying": underlying,
                    "as_of": as_of,
                    "bucket_days": int(b),
                    "atm_iv": float(v),
                    "source": source,
                    "computed_at": now,
                }
                for b, v in sorted(points.items())
            ]
        )
        con = self._lake.con
        name = f"_iv_hist_{uuid.uuid4().hex}"
        with registered(con, name, frame):
            con.execute(
                "INSERT INTO option_iv_history "
                "(underlying, as_of, bucket_days, atm_iv, source, computed_at) "
                f"SELECT underlying, as_of, bucket_days, atm_iv, source, computed_at FROM {name} "
                "ON CONFLICT (underlying, as_of, bucket_days) DO UPDATE SET "
                "atm_iv = EXCLUDED.atm_iv, source = EXCLUDED.source, "
                "computed_at = EXCLUDED.computed_at"
            )
        return len(frame)

    def series(
        self,
        underlying: str,
        bucket_days: int,
        start: date,
        end: date,
        *,
        real_only: bool = False,
    ) -> list[tuple[date, float]]:
        """The bucket's stored vol by day. ``real_only`` leaves out the days
        whose chain holds generated quotes."""
        rows = self._lake.con.execute(
            "SELECT as_of, atm_iv, source FROM option_iv_history "
            "WHERE underlying = ? AND bucket_days = ? AND as_of BETWEEN ? AND ? ORDER BY as_of",
            [underlying, bucket_days, start, end],
        ).fetchall()
        return [(_day(d), float(v)) for d, v, s in rows if not (real_only and _generated(s))]

    def stats(
        self,
        underlying: str,
        as_of: date,
        *,
        bucket_days: int = 30,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    ) -> IvStats | None:
        """IV rank and percentile of the last history day on or before
        ``as_of``, over the ``lookback_days`` before it (``None``: no history)."""
        row = self._lake.con.execute(
            "SELECT as_of, source FROM option_iv_history "
            "WHERE underlying = ? AND bucket_days = ? AND as_of <= ? ORDER BY as_of DESC LIMIT 1",
            [underlying, bucket_days, as_of],
        ).fetchone()
        if row is None:
            return None
        day = _day(row[0])
        series = self.series(
            underlying,
            bucket_days,
            day - timedelta(days=lookback_days - 1),
            day,
            real_only=not _generated(row[1]),
        )
        values = [v for _, v in series]
        current = values[-1]
        rank, percentile = iv_rank_percentile(values, current)
        enough = len(values) >= MIN_HISTORY_DAYS
        return IvStats(
            underlying=underlying,
            bucket_days=bucket_days,
            as_of=day,
            iv=current,
            days=len(values),
            lookback_days=lookback_days,
            rank=rank if enough else None,
            percentile=percentile if enough else None,
            low=min(values),
            high=max(values),
        )


def record_iv_history(
    lake: DuckDBLake,
    underlying: str,
    days: Iterable[date],
    *,
    market: PricingMarket | None = None,
) -> int:
    """Work out and store the history rows of ``underlying`` on ``days``
    from the stored chains (every source, as a chain view reads them; the
    row names them). Returns the rows written."""
    store, history = OptionStore(lake), IvHistoryStore(lake)
    written = 0
    for day in sorted(set(days)):
        points = atm_ivs(store.chain(underlying, day), market=market)
        sources = ",".join(store.sources([underlying], day, day))
        written += history.upsert(underlying, day, points, sources)
    return written


def lake_market(lake: DuckDBLake) -> PricingMarket | None:
    """The Treasury market the history is priced in, ``None`` (flat) when
    the lake cannot give one."""
    from stonks.options.market import PricingMarket
    from stonks.options.rates import TreasuryRateCurve

    try:
        return PricingMarket(TreasuryRateCurve.from_lake(lake))
    except Exception as exc:  # a lake without yields still records history
        _log.info("options.iv_history.flat_market", error=type(exc).__name__)
        return None
