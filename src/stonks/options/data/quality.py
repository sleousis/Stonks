"""Quote quality checks for option chains (REQ-ADV-OPTDATA-11).

A chain row is flagged when its market cannot be trusted:

- ``one_sided``: only one of bid and ask is a positive price;
- ``crossed``: the bid is above the ask;
- ``below_intrinsic``: an American contract's mid is below what exercise
  is worth now (a European contract may trade there, so it is not flagged).

A flagged row stays stored (it is what the vendor sent), but our implied
vol is never solved from it (``analytics.analyze``), and each ingest run
counts the flags on its ``ingest_runs`` row. A row with neither a bid nor
an ask is not a bad quote, just no market: it is not flagged.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from stonks.core.options import OptionContract

QuoteFlag = Literal["one_sided", "crossed", "below_intrinsic"]

#: How far below intrinsic a mid may sit before it is flagged (rounding of
#: quotes to the cent leaves half a cent either way).
INTRINSIC_TOLERANCE = 0.005


def _positive(x: float | None) -> bool:
    return x is not None and x > 0


def quote_flag(
    contract: OptionContract,
    bid: float | None,
    ask: float | None,
    spot: float | None,
) -> QuoteFlag | None:
    """The first quality problem of one quote, or ``None`` when it is fine."""
    has_bid, has_ask = _positive(bid), _positive(ask)
    if has_bid != has_ask:
        return "one_sided"
    if not has_bid:
        return None
    assert bid is not None and ask is not None
    if bid > ask:
        return "crossed"
    if spot and contract.style == "american":
        mid = (bid + ask) / 2.0
        if mid < contract.intrinsic(spot) - INTRINSIC_TOLERANCE:
            return "below_intrinsic"
    return None


@dataclass
class QualityTally:
    """Quotes checked and flagged in one ingest run, by flag."""

    checked: int = 0
    flags: Counter[str] = field(default_factory=Counter[str])

    def add(self, flags: Iterable[QuoteFlag | None]) -> None:
        for flag in flags:
            self.checked += 1
            if flag is not None:
                self.flags[flag] += 1

    @property
    def flagged(self) -> int:
        return sum(self.flags.values())

    def as_dict(self) -> dict[str, object]:
        """The run's ``quality_json`` (read back by ``IngestQualityView``)."""
        return {
            "quotes_checked": self.checked,
            "quotes_flagged": self.flagged,
            "reasons": dict(sorted(self.flags.items())),
        }
