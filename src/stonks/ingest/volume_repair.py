"""Find and correct stored daily bars whose volume is not as traded.

Until migration 042 the EODHD bars went into the lake with the vendor's
volume, restated for every split up to the moment of the fetch. Before a ten
for one split it is ten times the shares that traded, so close times volume
is ten times the money. A series topped up over the years mixes both.

- :func:`volume_report` reads the lake and changes nothing. It names the
  splits where the money traded per day jumps by about the split ratio, says
  per market and direction how many of the splits do, and counts the series a
  correction would go through.
- :func:`correct_volume` replaces the volume of one ticker's bars from before
  its last split with the vendor's figure as traded. Prices stay. The old and
  new volumes go to a backup file first. The backfill phase ``daily_volume``
  runs it over every series, only when a person asks for that phase.
- :func:`restore_volume` puts backed up volumes back.

The operator entry point, with ``stonks serve`` stopped::

    uv run python -m stonks.ingest.volume_repair check [--tickers AAPL.US] [--lake COPY]
    uv run stonks ingest backfill run --phases daily_volume     # the correction
    uv run python -m stonks.ingest.volume_repair restore [--tickers AAPL.US] --yes
"""

from __future__ import annotations

import argparse
import math
import os
import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import cast

import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.clock import today as utc_today
from stonks.core.interval import Interval
from stonks.ingest.schemas import RawPriceBar
from stonks.ingest.share_volume import refuse_other_basis
from stonks.logging import get_logger
from stonks.store.duck import connect_memory, registered
from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.ingest.volume_repair")

#: Backfill phase that runs the correction.
PHASE_ID = "daily_volume"
#: Requests per corrected ticker: its history and its splits.
CALLS_PER_TICKER = 2
#: Share a stored volume may differ from the vendor's and stay. It covers the
#: vendor's rounding, and is smaller than the smallest split on record.
SAME_VOLUME = 0.01
#: The check compares the median money traded this many days on each side.
_CHECK_DAYS = 45
#: Fewer bars than this on a side say nothing.
_CHECK_BARS = 5
#: Smaller splits drown in the usual swings of a stock's volume.
_CHECK_RATIO = 1.5
_CHUNK = 500
_START, _END = datetime(1900, 1, 1), datetime(2200, 1, 1)
#: Who wrote the bars a restore put back.
_RESTORE_SOURCE = "volume_restore"
_BACKUP_COLUMNS = ("ticker", "timestamp", "old_volume", "new_volume")


@dataclass(frozen=True)
class MeasuredSplit:
    """A stored split with enough bars on both sides to compare the money
    traded per day."""

    ticker: str
    ex_date: date
    ratio: float
    #: Median close times volume before the split over the one after it:
    #: about 1 when the volume is as traded, about ``ratio`` when it is in
    #: the shares of after the split.
    before_over_after: float

    @property
    def shows_fault(self) -> bool:
        """Whether the money moves by nearer the split ratio than nothing."""
        moved, split = math.log(self.before_over_after), math.log(self.ratio)
        return abs(moved - split) < abs(moved)


@dataclass(frozen=True)
class VolumeReport:
    #: Series with a split after their first bar.
    with_split: int
    #: Those whose basis is not on record: the correction goes through them.
    unknown: list[str] = field(default_factory=list)
    #: The splits of those that could be measured.
    splits: list[MeasuredSplit] = field(default_factory=list)
    #: The same for the series on record as traded. A few of them jump by
    #: chance, and more than a few would say that the record is wrong.
    on_record: list[MeasuredSplit] = field(default_factory=list)

    @property
    def jumps(self) -> list[MeasuredSplit]:
        return [s for s in self.splits if s.shows_fault]

    @property
    def calls(self) -> int:
        return len(self.unknown) * CALLS_PER_TICKER


@dataclass(frozen=True)
class Correction:
    changed: int
    #: Bars from before the last split the vendor sent no volume for. They
    #: keep their volume, and the series keeps its unknown basis.
    unmatched: int
    backup: Path | None = None


def backup_dir(lake: DuckDBLake) -> Path:
    """Where the old volumes are kept, next to the lake."""
    return lake.path.parent / "repairs" / "daily_volume"


# ---- what is stored ----------------------------------------------------------------


def _split_series(lake: DuckDBLake, tickers: Collection[str] | None, today: date) -> pd.DataFrame:
    """``ticker, first_split, last_split`` of the tickers with a split."""
    named = "" if tickers is None else " AND ticker = ANY(?)"
    params: list[object] = [today] if tickers is None else [today, sorted(set(tickers))]
    return lake.con.execute(
        "SELECT ticker, MIN(date) AS first_split, MAX(date) AS last_split FROM stock_splits"
        f" WHERE ratio > 0 AND ratio <> 1 AND date <= ?{named} GROUP BY ticker ORDER BY ticker",
        params,
    ).fetchdf()


def series_with_split(
    lake: DuckDBLake, tickers: Collection[str] | None = None, *, today: date | None = None
) -> tuple[list[str], list[str]]:
    """The stored daily series with a split after their first bar, and the
    ones among them whose volume basis is not on record."""
    splits = _split_series(lake, tickers, today or utc_today(SYSTEM_CLOCK))
    last_split = {
        str(ticker): pd.Timestamp(day)
        for ticker, day in zip(splits["ticker"], splits["last_split"], strict=True)
    }
    names = list(last_split)
    held: list[str] = []
    unknown: list[str] = []
    for start in range(0, len(names), _CHUNK):
        chunk = names[start : start + _CHUNK]
        spans = lake.bar_spans(chunk, Interval.DAY_1)
        chunk = [t for t in chunk if t in spans and pd.Timestamp(spans[t][0]) < last_split[t]]
        held += chunk
        unknown += lake.unknown_volume(chunk, Interval.DAY_1)
    return held, unknown


def measured_splits(
    lake: DuckDBLake, tickers: Collection[str] | None = None, *, today: date | None = None
) -> list[MeasuredSplit]:
    """The money traded per day before and after each split, over the bars on
    both sides up to the next split."""
    today = today or utc_today(SYSTEM_CLOCK)
    names = [str(t) for t in _split_series(lake, tickers, today)["ticker"]]
    out: list[MeasuredSplit] = []
    for start in range(0, len(names), _CHUNK):
        chunk = names[start : start + _CHUNK]
        rows = lake.con.execute(
            f"""
            WITH split AS (
                SELECT ticker, date AS ex_date, ratio,
                       LAG(date) OVER w AS previous, LEAD(date) OVER w AS next
                  FROM stock_splits
                 WHERE ticker = ANY(?) AND ratio > 0 AND ratio <> 1 AND date <= ?
                WINDOW w AS (PARTITION BY ticker ORDER BY date)
            ), money AS (
                SELECT ticker, CAST(timestamp AS DATE) AS day, close * volume AS traded
                  FROM {lake.bars_for(chunk, Interval.DAY_1)}
                 WHERE interval = '1d' AND ticker = ANY(?) AND close > 0 AND volume > 0
            )
            SELECT s.ticker, s.ex_date, s.ratio,
                   MEDIAN(m.traded) FILTER (WHERE m.day < s.ex_date) AS before,
                   MEDIAN(m.traded) FILTER (WHERE m.day >= s.ex_date) AS after
              FROM split s JOIN money m ON m.ticker = s.ticker
               AND m.day >= greatest(s.ex_date - ?, coalesce(s.previous, DATE '1900-01-01'))
               AND m.day < least(s.ex_date + ?, coalesce(s.next, DATE '2200-01-01'))
             WHERE greatest(s.ratio, 1 / s.ratio) >= ?
             GROUP BY s.ticker, s.ex_date, s.ratio
            HAVING COUNT(*) FILTER (WHERE m.day < s.ex_date) >= ?
               AND COUNT(*) FILTER (WHERE m.day >= s.ex_date) >= ?
             ORDER BY s.ticker, s.ex_date
            """,
            [chunk, today, chunk, _CHECK_DAYS, _CHECK_DAYS, _CHECK_RATIO, _CHECK_BARS, _CHECK_BARS],
        ).fetchall()
        out.extend(
            MeasuredSplit(str(ticker), ex_date, float(ratio), before / after)
            for ticker, ex_date, ratio, before, after in rows
        )
    return out


def volume_report(
    lake: DuckDBLake, tickers: Collection[str] | None = None, *, today: date | None = None
) -> VolumeReport:
    """What a correction would go through, and where the fault shows."""
    held, unknown = series_with_split(lake, tickers, today=today)
    of_unknown = set(unknown)
    splits = measured_splits(lake, held, today=today)
    return VolumeReport(
        len(held),
        unknown,
        [s for s in splits if s.ticker in of_unknown],
        [s for s in splits if s.ticker not in of_unknown],
    )


# ---- the correction --------------------------------------------------------------------


def correct_volume(lake: DuckDBLake, ticker: str, rows: Iterable[RawPriceBar]) -> Correction:
    """Put the stored volume of ``ticker``'s bars from before its last split
    on the vendor's ``rows``, whose volume is as traded. Only the volume of a
    bar that differs is written, after the backup. Running it again, or after
    a stop at any point, comes to the same result."""
    sent = {r.date: r.volume for r in refuse_other_basis(rows)}
    splits = _split_series(lake, [ticker], utc_today(SYSTEM_CLOCK))
    stored = lake.get_bars(ticker, Interval.DAY_1, _START, _END)
    if splits.empty or stored.empty:
        return Correction(0, 0)
    last_split = pd.Timestamp(cast(date, splits["last_split"].iloc[0]))
    stamps = pd.to_datetime(stored["timestamp"])
    # to_numeric keeps a Series a Series; its typing covers every input kind
    old = cast(pd.Series, pd.to_numeric(stored["volume"], errors="coerce")).astype(float)
    new = pd.Series([sent.get(s.date()) for s in stamps], index=stored.index, dtype=float)
    # a bar without volume, then and now, has nothing to correct
    early = (stamps < last_split) & (old > 0)
    unmatched = int((early & ~(new > 0)).sum())
    off = cast(pd.Series, old - new).abs()
    wrong = early & (new > 0) & (off > new * SAME_VOLUME)
    path: Path | None = None
    if wrong.any():
        bars = cast(pd.DataFrame, stored.loc[wrong])
        volumes = cast(pd.Series, new[wrong]).astype("int64")
        path = _write_backup(backup_dir(lake), bars, volumes)
        lake.upsert_bars(bars.assign(volume=volumes), interval=Interval.DAY_1, log_revisions=False)
    # also when no daily bar differs: the run before may have stopped here
    _rebuild_derived(lake, ticker)
    if unmatched == 0:
        lake.label_volume_basis(ticker, Interval.DAY_1, "as_traded")
    return Correction(int(wrong.sum()), unmatched, path)


def _write_backup(folder: Path, bars: pd.DataFrame, volumes: pd.Series) -> Path:
    """The old and new volume of ``bars``, whole or not at all."""
    folder.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame(
        {
            "ticker": bars["ticker"].astype(str),
            "timestamp": pd.to_datetime(bars["timestamp"]),
            "old_volume": bars["volume"].astype("int64"),
            "new_volume": volumes,
        }
    )
    # the name sorts by time, and a second run never replaces a first backup
    stamp = SYSTEM_CLOCK.now().strftime("%Y%m%dT%H%M%S%f")
    path = folder / f"{stamp}-{uuid.uuid4().hex[:8]}.parquet"
    part = path.with_suffix(".part")
    target = str(part).replace("'", "''")
    with closing(connect_memory()) as con, registered(con, "saved", frame):
        con.execute(f"COPY saved TO '{target}' (FORMAT PARQUET)")
    os.replace(part, path)
    return path


def read_backup(path: Path) -> pd.DataFrame:
    """The ``ticker, timestamp, old_volume, new_volume`` of one backup file."""
    names = ", ".join(_BACKUP_COLUMNS)
    with closing(connect_memory()) as con:
        return con.execute(f"SELECT {names} FROM read_parquet(?)", [str(path)]).fetchdf()


def _rebuild_derived(lake: DuckDBLake, ticker: str) -> None:
    """Weekly and longer bars built from the daily ones follow them."""
    writes = lake.bar_writes([ticker])
    for code in writes.loc[writes["source"] == "aggregate:1d", "interval"]:
        lake.aggregate_bars(ticker, Interval.DAY_1, Interval.parse(str(code)))


def restore_volume(lake: DuckDBLake, tickers: Collection[str] | None = None) -> dict[str, int]:
    """Put backed up volumes back, the newest backup first. A bar that holds
    another volume than the correction wrote is left alone. The bars put back
    per ticker with a backup, whose basis is then unknown again. Zero for one
    an earlier call already restored: its longer bars are built again, in case
    that call stopped before them."""
    wanted = None if tickers is None else set(tickers)
    restored: dict[str, int] = {}
    for path in sorted(backup_dir(lake).glob("*.parquet"), reverse=True):
        for name, group in read_backup(path).groupby("ticker"):
            ticker = str(name)
            if wanted is not None and ticker not in wanted:
                continue
            restored[ticker] = restored.get(ticker, 0) + _restore(lake, ticker, group)
    for ticker, count in restored.items():
        if count:
            lake.label_volume_basis(ticker, Interval.DAY_1, None)
        _rebuild_derived(lake, ticker)
    _log.info("volume_repair.restored", tickers=len(restored), bars=sum(restored.values()))
    return restored


def _restore(lake: DuckDBLake, ticker: str, saved: pd.DataFrame) -> int:
    first, last = saved["timestamp"].min(), saved["timestamp"].max()
    stored = lake.get_bars(
        ticker, Interval.DAY_1, first.to_pydatetime(), (last + timedelta(days=1)).to_pydatetime()
    )
    if stored.empty:
        return 0
    held = stored.merge(saved[["timestamp", "old_volume", "new_volume"]], on="timestamp")
    ours = held[held["volume"] == held["new_volume"]]
    if ours.empty:
        return 0
    lake.upsert_bars(
        ours.assign(volume=ours["old_volume"]),
        interval=Interval.DAY_1,
        source=_RESTORE_SOURCE,
        log_revisions=False,
    )
    return len(ours)


# ---- operator entry point --------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    from stonks.config import load_settings

    parser = argparse.ArgumentParser(
        prog="python -m stonks.ingest.volume_repair", description=(__doc__ or "").split("\n\n")[0]
    )
    parser.add_argument("action", choices=("check", "restore"))
    parser.add_argument("--config", type=Path, default=None, help="settings TOML file")
    parser.add_argument("--lake", type=Path, default=None, help="lake file (overrides config)")
    parser.add_argument("--tickers", default=None, help="comma-separated tickers, default all")
    parser.add_argument("--limit", type=int, default=30, help="splits the check prints")
    parser.add_argument("--yes", action="store_true", help="restore without this only counts")
    args = parser.parse_args(argv)
    settings = load_settings(args.config) if args.config else load_settings()
    path = args.lake or settings.lake.path
    tickers = [t.strip() for t in args.tickers.split(",") if t.strip()] if args.tickers else None
    if args.action == "check":
        with DuckDBLake(path, read_only=True) as lake:
            _print_report(volume_report(lake, tickers), args.limit)
        return 0
    if not args.yes:
        with DuckDBLake(path, read_only=True) as lake:
            files = list(backup_dir(lake).glob("*.parquet"))
        print(f"{len(files)} backup files. Add --yes to put the old volumes back.")
        return 0
    with DuckDBLake(path) as lake:
        lake.migrate()
        restored = restore_volume(lake, tickers)
    if args.lake is None:  # a copy of the lake has no backfill of its own
        _reopen_units(settings.state.path, restored)
    changed = [count for count in restored.values() if count]
    print(f"put back the volume of {sum(changed):,} bars of {len(changed):,} tickers")
    return 0


def _reopen_units(state_path: Path, tickers: Collection[str]) -> None:
    """Let a later correction go through the restored tickers again."""
    from stonks.ingest.backfill.state import BackfillState
    from stonks.store.state import SqliteState

    if not tickers or not Path(state_path).exists():
        return
    with SqliteState(state_path) as sqlite:
        sqlite.migrate()
        BackfillState(sqlite).reopen(PHASE_ID, tickers)


def _print_report(report: VolumeReport, limit: int) -> None:
    print(
        f"{report.with_split:,} daily series have a split after their first bar."
        f" The volume basis of {len(report.unknown):,} is not on record."
    )
    print(
        f"The money traded per day jumps by about the split ratio at {len(report.jumps):,} splits."
    )
    for line in _per_market(report.splits):
        print(f"  {line}")
    for jump in report.jumps[:limit]:
        print(
            f"  {jump.ticker} {jump.ex_date} split {_split_words(jump.ratio)}:"
            f" {jump.before_over_after:.1f} times as much money before as after"
        )
    if len(report.jumps) > limit:
        print(f"  and {len(report.jumps) - limit:,} more")
    if report.on_record:
        jumps = sum(s.shows_fault for s in report.on_record)
        print(
            f"In series on record as traded, {jumps:,} of {len(report.on_record):,} splits"
            " jump like that. A few do by chance."
        )
    if report.unknown:
        print(
            f"The correction asks the vendor about {report.calls:,} times:"
            f" uv run stonks ingest backfill run --phases {PHASE_ID}"
        )


def _per_market(splits: Iterable[MeasuredSplit]) -> list[str]:
    """How many of the measured splits show the jump, per market, with
    reverse splits apart: the vendor's rule was checked against its answers
    for large US splits only."""
    markets: dict[str, list[MeasuredSplit]] = defaultdict(list)
    for split in splits:
        markets[split.ticker.rpartition(".")[2]].append(split)

    def count(held: list[MeasuredSplit], name: str) -> str:
        shown = sum(s.shows_fault for s in held)
        return f"{shown:,} of {len(held):,} {name}{'' if len(held) == 1 else 's'}"

    return [
        f"{market}: {count([s for s in held if s.ratio > 1], 'split')},"
        f" {count([s for s in held if s.ratio < 1], 'reverse split')}"
        for market, held in sorted(markets.items())
    ]


def _split_words(ratio: float) -> str:
    return f"{ratio:g} for 1" if ratio > 1 else f"1 for {1 / ratio:g}"


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
