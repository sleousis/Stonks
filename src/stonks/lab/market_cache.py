"""Market panels kept on disk between rank tests (REQ-LEAD-RANK-11).

A rank test reads every bar of its universe to mark the buckets: 11 million
rows for 3,000 names over 15 years. The next test of another ranking system
on the same names and dates needs the same tables, so they are kept as
plain numpy files next to the factor panels.

A panel is served only when the bars, corporate actions and price units
(pence or pounds) it was built from are unchanged (:func:`~stonks.factors.cache.data_fingerprint`) and the code
is the same (:func:`~stonks.factors.cache.slot_of`). Asset classes are read
from the lake each time. The newest ``keep`` panels stay, older ones go, so
the folder has a known size. Deleting it is always safe.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.factors.cache import data_fingerprint, slot_of
from stonks.fx.units import price_scales
from stonks.lab.vectorized import MarketPanel, asset_classes_of, market_panel, panel_window
from stonks.logging import get_logger

__all__ = ["MarketPanelCache", "cached_market_panel"]

_log = get_logger("stonks.lab.market_cache")
_TABLES = ("opens", "closes", "volumes", "price_factor")


class MarketPanelCache:
    """One folder per panel under ``root``: a numpy file per table."""

    def __init__(self, root: str | Path, *, keep: int = 2) -> None:
        self.root = Path(root)
        self.keep = keep

    def get(
        self, key: str, names: Sequence[str], interval: Interval, classes: Any
    ) -> MarketPanel | None:
        folder = self.root / key
        if not (folder / "index.npy").is_file():
            return None
        try:
            index = pd.DatetimeIndex(np.load(folder / "index.npy"))
            tables = {
                path.stem: pd.DataFrame(np.load(path), index=index, columns=list(names))
                for path in folder.glob("*.npy")
                if path.stem != "index"
            }
            stats = {k[6:]: v for k, v in tables.items() if k.startswith("stats_")}
            panel = MarketPanel(
                opens=tables["opens"],
                closes=tables["closes"],
                volumes=tables.get("volumes"),
                price_factor=tables.get("price_factor"),
                asset_classes=classes,
                stats=stats or None,
                interval=interval,
            )
        except Exception as exc:  # a torn file: read the lake instead
            _log.warning("market_cache.read_failed", error=str(exc))
            _drop(folder)
            return None
        with contextlib.suppress(OSError):
            os.utime(folder)  # used now, so it goes last
        return panel

    def put(self, key: str, panel: MarketPanel) -> None:
        """Keep ``panel``. A full disk costs the cache, never the test."""
        tables = {name: getattr(panel, name) for name in _TABLES}
        tables |= {f"stats_{k}": v for k, v in (panel.stats or {}).items()}
        tmp = self.root / f".{uuid.uuid4().hex}.tmp"
        try:
            tmp.mkdir(parents=True)
            np.save(tmp / "index.npy", panel.closes.index.to_numpy())
            for name, table in tables.items():
                if table is not None:
                    np.save(tmp / f"{name}.npy", table.to_numpy(dtype=float))
            os.replace(tmp, self.root / key)
        except OSError as exc:
            _log.warning("market_cache.write_failed", error=str(exc))
            _drop(tmp)
        self._trim()

    def _trim(self) -> None:
        with contextlib.suppress(OSError):
            kept = [p for p in self.root.iterdir() if p.is_dir() and not p.name.startswith(".")]
            kept.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for old in kept[self.keep :]:
                _drop(old)


def _drop(folder: Path) -> None:
    """Remove one folder this cache made."""
    shutil.rmtree(folder, ignore_errors=True)


def cached_market_panel(
    lake: Any,
    tickers: Sequence[str],
    start: Any,
    end: Any,
    *,
    interval: Interval,
    cost_model: Any,
    cache: MarketPanelCache | None,
) -> MarketPanel:
    """:func:`~stonks.lab.vectorized.market_panel`, from ``cache`` when the
    same tables were built from the same data."""

    def build() -> MarketPanel:
        return market_panel(lake, tickers, start, end, interval=interval, cost_model=cost_model)

    if cache is None:
        return build()
    names = list(dict.fromkeys(tickers))
    warm, lo, hi = panel_window(start, end, cost_model)
    data = data_fingerprint(lake, names, interval.code, warm, hi)
    if data is None:
        return build()
    spec = getattr(cost_model, "market_stats_spec", None)
    units = sorted(price_scales(lake, names).items())
    key = f"{slot_of('market_panel', names, (lo, hi), interval.code, repr((spec, units)))}.{data}"
    found = cache.get(key, names, interval, asset_classes_of(lake, names))
    if found is not None:
        return found
    panel = build()
    if len(panel.closes.index):
        cache.put(key, panel)
    return panel
