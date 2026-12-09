"""Default publication lags of macro series (REQ-DATA-PIT-6, Owner DATA5,
P12).

A macro print describes a period and is published some time after the
period ends. Each series carries a default lag, so a read with no lag
never sees a print before it was public:

- a named indicator's own lag (:data:`INDICATOR_LAGS`), else
- the lag of its cadence (:data:`PERIOD_LAGS`): monthly 15 days,
  quarterly 30, annual 90. A row with no cadence (a daily close such as
  the VIX) is known when its day ends.

A caller may pass a longer lag. A shorter one needs ``allow_shorter_lag``,
so a strategy never reads a print early without saying so.

Sources for the defaults: US CPI and payrolls come out one to three weeks
after the month, the first GDP estimate about four weeks after the
quarter (BEA release schedule), and annual World Bank style series months
into the next year (ALFRED vintages, https://alfred.stlouisfed.org/).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import MappingProxyType

#: Days after its period ends a print of each cadence is public.
PERIOD_LAGS: Mapping[str, int] = MappingProxyType({"monthly": 15, "quarterly": 30, "annual": 90})

#: Per-series lags that differ from their cadence's.
INDICATOR_LAGS: Mapping[str, int] = MappingProxyType({"vix_spot": 0, "vix_3m": 0})


class ShorterLagError(ValueError):
    """A lag below the series' default was passed without saying so."""


def default_lag_sql(indicator: str) -> str:
    """SQL for a row's default lag in days (reads the row's ``period``)."""
    if indicator in INDICATOR_LAGS:
        return str(int(INDICATOR_LAGS[indicator]))
    cases = " ".join(f"WHEN '{p}' THEN {int(d)}" for p, d in PERIOD_LAGS.items())
    return f"(CASE period {cases} ELSE 0 END)"


def default_lag(indicator: str, period: str | None) -> int:
    """The default lag of one row of ``indicator`` with cadence ``period``."""
    if indicator in INDICATOR_LAGS:
        return int(INDICATOR_LAGS[indicator])
    return int(PERIOD_LAGS.get(period or "", 0))


def check_lag(
    indicator: str, periods: Iterable[str | None], lag: int, *, allow_shorter_lag: bool
) -> None:
    """Raise :class:`ShorterLagError` when ``lag`` is shorter than the
    default of any cadence in ``periods`` and the caller did not allow it."""
    if allow_shorter_lag:
        return
    floor = max((default_lag(indicator, p) for p in set(periods)), default=0)
    if lag < floor:
        raise ShorterLagError(
            f"publication lag {lag} days is shorter than the {floor} day default of"
            f" {indicator!r}; pass allow_shorter_lag=True to use it anyway"
        )
