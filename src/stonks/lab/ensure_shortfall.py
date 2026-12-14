"""What a data fetch before a lab run could not get (REQ-DATA-ENS-10).

An ensure (``stonks.ingest.ensure``) can fail as a whole (no vendor budget,
no data source) or for some tickers. Either way the lab run may go on with
the prices the lake holds, but never quietly: the preflight turns an
:class:`EnsureShortfall` into an ``ensure_incomplete`` issue that names the
tickers, which a strict run treats as an error.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: What people read when the fetch raised something that is not theirs to fix.
FETCH_FAILED = "the data source could not be read"


@dataclass(frozen=True)
class EnsureShortfall:
    #: Tickers the fetch asked for and did not get.
    failed: tuple[str, ...] = ()
    #: Why the whole fetch failed, in plain words (``None``: only some tickers did).
    error: str | None = None

    @classmethod
    def of_report(cls, report: Any) -> EnsureShortfall | None:
        """The shortfall of an :class:`~stonks.ingest.ensure.EnsureReport`
        (``None`` when every ticker was fetched or up to date)."""
        failed = tuple(getattr(report, "failed", ()) or ())
        return cls(failed=failed) if failed else None

    @classmethod
    def of_error(cls, error: BaseException | str | None) -> EnsureShortfall:
        """The shortfall of a fetch that failed as a whole. An exception's
        own text may hold vendor detail, so only the budget's plain sentence
        is kept; a string is taken as already plain (``jobs.error``)."""
        from stonks.ingest.vendor_budget import VendorBudgetExhausted

        if isinstance(error, str) and error.strip():
            return cls(error=error.strip())
        if isinstance(error, VendorBudgetExhausted):
            return cls(error=str(error))
        return cls(error=FETCH_FAILED)
