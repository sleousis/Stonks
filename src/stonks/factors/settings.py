"""``[factors]`` settings (roadmap 22.2): where factor panels are cached."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:  # pragma: no cover
    from stonks.factors.cache import PanelCache
    from stonks.lab.market_cache import MarketPanelCache

__all__ = ["FactorSettings", "make_market_cache", "make_panel_cache"]

#: Folder next to the lake file when ``cache_dir`` is not set.
DEFAULT_CACHE_FOLDER = "factor_panels"


class FactorSettings(BaseModel):
    """``[factors]``: the panel cache and what one request may compute."""

    model_config = ConfigDict(extra="forbid")

    #: ``parquet``: one file per panel, kept across restarts; ``memory``: this
    #: process only; ``off``: compute every time.
    cache: Literal["parquet", "memory", "off"] = "parquet"
    #: Folder for Parquet panels (default: ``factor_panels`` next to the lake).
    cache_dir: Path | None = None
    #: Disk space the Parquet panels may take, in GB. A write over it deletes
    #: the least recently used panels, which are computed again when asked
    #: for. A panel of 500 names over 10 years of daily bars takes about
    #: 10 MB, so the default holds about three benches of the 158 factors.
    cache_max_gb: float = Field(default=5.0, gt=0, le=10_000)
    #: Panels kept by the memory cache.
    memory_panels: int = Field(default=64, ge=1, le=10_000)
    #: Price tables of whole universes kept next to the Parquet panels, so
    #: another rank test on the same names and dates starts at once. One
    #: takes about 0.6 GB for 3,000 names over 15 years. 0 keeps none.
    market_panels: int = Field(default=2, ge=0, le=20)
    #: Values on a date for more names than this are refused with
    #: ``needs_job`` and run as the ``factor_values`` job.
    values_job_tickers: int = Field(default=1_000, ge=1, le=1_000_000)
    #: Seconds values on a date may take inside a request.
    request_seconds: float = Field(default=2.0, gt=0, le=600)


def make_panel_cache(settings: FactorSettings, lake_path: Path) -> PanelCache | None:
    """The cache ``settings`` ask for (``None`` when it is off)."""
    # Imported here: the cache needs pandas and DuckDB, the settings do not.
    from stonks.factors.cache import MemoryPanelCache, ParquetPanelCache

    if settings.cache == "off":
        return None
    if settings.cache == "memory":
        return MemoryPanelCache(settings.memory_panels)
    root = settings.cache_dir or Path(lake_path).parent / DEFAULT_CACHE_FOLDER
    return ParquetPanelCache(root, max_bytes=int(settings.cache_max_gb * 1_000_000_000))


def make_market_cache(settings: FactorSettings, lake_path: Path) -> MarketPanelCache | None:
    """Where rank tests keep their price tables (``None``: nowhere)."""
    from stonks.lab.market_cache import MarketPanelCache

    if settings.cache != "parquet" or not settings.market_panels:
        return None
    root = settings.cache_dir or Path(lake_path).parent / DEFAULT_CACHE_FOLDER
    return MarketPanelCache(root / "market", keep=settings.market_panels)
