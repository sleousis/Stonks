"""Named preset screens (REQ-UNIV-SCR-21): a few well-known starting points
a person opens as an ordinary, editable screen. A first-time user with no
saved screen sees them first.

Each preset is a plain :class:`ScreenSpec`, so it runs, saves and turns into
a universe like any screen. Percent metrics take fractions (``0.15`` is
15%). Every preset keeps to stocks with some daily trading, so a thin or
odd listing does not top the list.
"""

from __future__ import annotations

from dataclasses import dataclass

from stonks.screener.spec import MetricFilter, ScreenSpec

#: Stocks only (no funds or ETFs), with at least this average daily dollar
#: volume over 20 sessions, in each instrument's own currency.
_LIQUID = 1_000_000.0


@dataclass(frozen=True)
class ScreenPreset:
    id: str
    name: str
    #: One plain sentence: what the screen looks for.
    description: str
    spec: ScreenSpec


def _stocks(**fields: object) -> ScreenSpec:
    return ScreenSpec.model_validate(
        {
            "asset_classes": ["equity"],
            "security_types": ["common_stock", "adr"],
            "min_adv": _LIQUID,
            **fields,
        }
    )


def _bound(metric: str, low: float | None = None, high: float | None = None) -> MetricFilter:
    return MetricFilter(metric=metric, min=low, max=high)


_PRESETS: tuple[ScreenPreset, ...] = (
    ScreenPreset(
        id="value",
        name="Value",
        description="Profitable companies priced low against their earnings and book value.",
        spec=_stocks(
            filters=[_bound("pe_ratio", 0.0, 15.0), _bound("pb_ratio", 0.0, 3.0)],
            sort_by="pe_ratio",
            descending=False,
            limit=50,
            columns=["dividend_yield", "market_cap"],
        ),
    ),
    ScreenPreset(
        id="momentum",
        name="Momentum",
        description="The strongest risers of the last six months that still trade near their highs.",
        spec=_stocks(
            min_price=5.0,
            filters=[_bound("return_6m", 0.10), _bound("from_high_52w", -0.10)],
            sort_by="return_6m",
            limit=50,
            columns=["return_1m", "return_12m"],
        ),
    ),
    ScreenPreset(
        id="quality",
        name="Quality",
        description="High return on equity, healthy margins and modest debt.",
        spec=_stocks(
            filters=[
                _bound("roe", 0.15),
                _bound("net_margin", 0.10),
                _bound("debt_to_equity", high=1.0),
            ],
            sort_by="roe",
            limit=50,
            columns=["revenue_growth"],
        ),
    ),
    ScreenPreset(
        id="new_highs",
        name="New 52-week highs",
        description="Closing at or within 1% of the highest close of the past year.",
        spec=_stocks(
            filters=[_bound("from_high_52w", -0.01)],
            sort_by="return_3m",
            limit=100,
            columns=["from_high_52w"],
        ),
    ),
    ScreenPreset(
        id="dividend",
        name="Dividend income",
        description="Steady payers with a yield between 3% and 12% that still earn a profit.",
        spec=_stocks(
            filters=[_bound("dividend_yield", 0.03, 0.12), _bound("pe_ratio", 0.0)],
            sort_by="dividend_yield",
            limit=50,
            columns=["pe_ratio", "market_cap"],
        ),
    ),
)


def screen_presets() -> list[ScreenPreset]:
    """Every preset, in the order the console offers them."""
    return list(_PRESETS)


def preset_for(preset_id: str) -> ScreenPreset:
    for preset in _PRESETS:
        if preset.id == preset_id:
            return preset
    raise KeyError(f"unknown preset {preset_id!r}; choose one of {[p.id for p in _PRESETS]}")
