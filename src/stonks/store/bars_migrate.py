"""Move a lake's bars between the DuckDB table and the Parquet store.

    uv run python -m stonks.store.bars_migrate                 # to [lake.bars].backend
    uv run python -m stonks.store.bars_migrate --to parquet
    uv run python -m stonks.store.bars_migrate --lake data/lake.duckdb --to duckdb
    uv run python -m stonks.store.bars_migrate --rebuild-index    # fill bar_series

The target defaults to ``[lake.bars] backend`` of the config
(``config/default.toml`` unless ``--config`` is given), the lake to
``[lake] path``. The copy is verified per (ticker, interval) by row count
and checksum before the lake switches; on a mismatch nothing changes.
Stop ``stonks serve`` first: the migration needs the lake's write lock.

``--rebuild-index`` fills the ``bar_series`` index (lake migration 027)
from every Parquet file, once, for a store that held bars before the
index existed. Writes keep it current after that.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from stonks.config import load_settings
from stonks.store.lake import DuckDBLake


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m stonks.store.bars_migrate", description=__doc__.split("\n\n")[0]
    )
    parser.add_argument("--config", type=Path, default=None, help="settings TOML file")
    parser.add_argument("--lake", type=Path, default=None, help="lake file (overrides config)")
    parser.add_argument(
        "--to", choices=("duckdb", "parquet"), default=None, help="target bar store"
    )
    parser.add_argument(
        "--rebuild-index",
        action="store_true",
        help="fill the bar_series index from the Parquet files (stop stonks serve first)",
    )
    args = parser.parse_args(argv)
    settings = load_settings(args.config) if args.config else load_settings()
    path = args.lake or settings.lake.path
    if args.rebuild_index:
        return _rebuild_index(path)
    target = args.to or settings.lake.bars.backend
    with DuckDBLake(path) as lake:
        lake.migrate()
        if lake.bar_backend == target:
            print(f"{path}: bars already in {target}; nothing to do")
            return 0
        if target == "parquet":
            report = lake.migrate_bars_to_parquet()
        else:
            report = lake.migrate_bars_to_duckdb()
    print(
        f"{path}: moved {report.rows} bars ({report.series} series, {report.files} files) "
        f"to {report.backend} in {report.seconds}s; checksums verified"
    )
    if target == "duckdb":
        print(
            f"the Parquet files under {Path(path).parent / 'bars'} were kept; delete them by hand"
        )
    return 0


def _rebuild_index(path: Path) -> int:
    with DuckDBLake(path) as lake:
        lake.migrate()
        if lake.bar_backend != "parquet":
            print(f"{path}: bars are in the DuckDB table, which needs no index; nothing to do")
            return 0

        def progress(series: int, files: int) -> None:
            print(f"  {series} series, {files} files indexed", flush=True)

        report = lake.rebuild_bar_series(progress=progress)
    print(
        f"{path}: indexed {report.series} series ({report.rows} bars, {report.files} files) "
        f"in {report.seconds}s"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
