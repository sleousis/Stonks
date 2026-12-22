"""Facts about the person and the install in the chat's turn context.

- CHAT-MEM-13: the person's portfolios by name, id, PAPER or LIVE, live
  stage and base currency, never their holdings, so the model can ask which
  one (``ask_user``, CHAT-TOOL-7) without a tool call first.
- CHAT-MEM-14: the data plan limits that apply (for example the EODHD free
  tier: daily prices only, one year), so the model never promises data the
  lake cannot hold.

Pure formatting. The app layer reads the rows and the plan limits
(:func:`stonks.ingest.ensure.vendor_limits`) and passes them here.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

#: Portfolios listed by name; the rest are counted.
PORTFOLIO_LIMIT = 20
#: A portfolio name is cut to this many characters.
NAME_CHARS = 60
#: Plain vendor names for the plan line.
VENDORS = {"eodhd": "EODHD", "yahoo": "Yahoo Finance"}

_UNSAFE = re.compile(r'[<>"`]')


@dataclass(frozen=True)
class PortfolioFact:
    id: str
    name: str
    live: bool
    stage: str
    base_currency: str


@dataclass(frozen=True)
class PlanFact:
    source: str
    plan: str
    #: Days of daily history the plan serves (``None``: no limit).
    max_history_days: int | None
    fundamentals: bool
    intraday: bool

    @classmethod
    def of(cls, source: str, plan: str, limits: Any) -> PlanFact:
        """From a :class:`~stonks.ingest.ensure.VendorLimits`."""
        return cls(
            source=source,
            plan=plan,
            max_history_days=limits.max_history_days,
            fundamentals=bool(getattr(limits, "fundamentals", True)),
            intraday=bool(limits.intraday),
        )


def _clean(text: str, limit: int) -> str:
    """One line of the person's own text that cannot open or close a tag."""
    flat = _UNSAFE.sub("", " ".join(text.split()))
    return flat[:limit].rstrip() or "(no name)"


def portfolios_block(facts: Sequence[PortfolioFact], *, limit: int = PORTFOLIO_LIMIT) -> str:
    """The person's portfolios, one line each (CHAT-MEM-13)."""
    if not facts:
        return (
            "The person has no portfolios yet. Tools that need one cannot run until they"
            " create one in Portfolios."
        )
    rows = [
        f'- "{_clean(f.name, NAME_CHARS)}" (id {_clean(f.id, NAME_CHARS)}):'
        f" {'LIVE' if f.live else 'PAPER'}, live stage {f.stage},"
        f" base currency {(f.base_currency or 'USD').upper()}"
        for f in facts[:limit]
    ]
    more = len(facts) - limit
    if more > 0:
        rows.append(f"- and {more} more (call list_portfolios to see them)")
    return (
        "The person's portfolios (names and modes only, holdings are not listed here:"
        " read them with a tool). When a request could mean more than one, ask with"
        " ask_user:\n" + "\n".join(rows)
    )


def _plan_line(fact: PlanFact) -> str:
    vendor = VENDORS.get(fact.source, fact.source)
    days = fact.max_history_days
    history = f"the last {days} days" if days else "full daily history"
    if not fact.fundamentals and not fact.intraday:
        return f"{vendor} {fact.plan}: daily prices only, {history}. No fundamentals, no intraday."
    serves = ["daily prices", history]
    serves.append("fundamentals" if fact.fundamentals else "no fundamentals")
    serves.append("intraday bars" if fact.intraday else "no intraday")
    return f"{vendor} {fact.plan}: " + ", ".join(serves) + "."


def data_plan_block(facts: Sequence[PlanFact]) -> str:
    """The data plan limits that apply (CHAT-MEM-14). Empty without plans."""
    if not facts:
        return ""
    lines = " ".join(_plan_line(f) for f in facts)
    return (
        f"Data plan: {lines} Never promise data the plan cannot hold. Say what is missing and why."
    )


__all__ = [
    "PORTFOLIO_LIMIT",
    "PlanFact",
    "PortfolioFact",
    "data_plan_block",
    "portfolios_block",
]
