"""The fixed sample of the load check (REQ-LEAD-HIST-10): 200 US companies,
50 of them delisted, and five line items.

Companies are taken among those with figures as filed stored, in the order
of a hash of their ticker, so the same lake always gives the same sample
and a company stays in it while more are loaded around it. Delisted names
come from :func:`stonks.ingest.sec_match.delisted_us_ciks` (REQ-LEAD-HIST-11).
When fewer delisted names are loaded than asked, active names fill the
gap and :class:`CheckSample` says so."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from stonks.ingest.sec_match import delisted_us_ciks

__all__ = ["SAMPLE_LINE_ITEMS", "CheckSample", "choose_sample"]

#: One line item of each kind: sales, profit, size, equity and cash.
SAMPLE_LINE_ITEMS: tuple[str, ...] = (
    "revenue",
    "net_income",
    "total_assets",
    "total_stockholder_equity",
    "operating_cash_flow",
)


@dataclass(frozen=True)
class CheckSample:
    active: tuple[str, ...]
    delisted: tuple[str, ...]
    #: Delisted names asked for that the lake could not give.
    delisted_short: int

    @property
    def tickers(self) -> list[str]:
        return sorted({*self.active, *self.delisted})


def _order(ticker: str, seed: int) -> str:
    return hashlib.sha256(f"{seed}:{ticker}".encode()).hexdigest()


def choose_sample(lake: Any, *, size: int = 200, delisted: int = 50, seed: int = 0) -> CheckSample:
    """The check's companies (module doc). Reads the lake only."""
    loaded = {
        str(t)
        for t in lake.sql("SELECT DISTINCT ticker FROM filed_fact_versions")["ticker"]
        if str(t).upper().endswith(".US") or "." not in str(t)
    }
    gone = sorted(set(delisted_us_ciks(lake)) & loaded, key=lambda t: _order(t, seed))
    picked_gone = gone[:delisted]
    live = sorted(loaded - set(gone), key=lambda t: _order(t, seed))
    picked_live = live[: size - len(picked_gone)]
    return CheckSample(
        active=tuple(sorted(picked_live)),
        delisted=tuple(sorted(picked_gone)),
        delisted_short=max(0, delisted - len(picked_gone)),
    )
