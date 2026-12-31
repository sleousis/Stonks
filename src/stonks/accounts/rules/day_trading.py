"""Which day trading rule a broker applies to an account (REQ-LEAD-INTRA-6).

Three rules are possible for a margin account today:

- ``pattern_day_trader``: the old count. Under 25,000 USD at most three day
  trades in five business days.
- ``intraday_margin``: the intraday margin standard that replaced the count
  and its 25,000 USD minimum on 2026-06-04 (FINRA Regulatory Notice 26-10).
  Nothing counts day trades. The account must cover its maintenance margin
  during the day, and one that keeps falling short may be frozen for 90
  days. US brokers may phase it in until 2027-10-20.
- ``none``: no day trading rule applies to the account.

Only the broker knows which one it applies, so the owner records it on the
account profile with the day the broker confirmed it. Without that word the
old count holds, since it is the strictest. After the phase-in no US broker
may apply the old count, so the new standard holds instead of it.

A cash account has no day trading rule. It trades with settled cash only.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Literal, get_args

if TYPE_CHECKING:
    from stonks.accounts.rules import AccountProfile

DayTradingRule = Literal["pattern_day_trader", "intraday_margin", "none"]
DAY_TRADING_RULES: tuple[DayTradingRule, ...] = get_args(DayTradingRule)

#: The first day of the intraday margin standard.
STANDARD_STARTS = date(2026, 6, 4)
#: The last day a US broker may still apply the old count.
PHASE_IN_ENDS = date(2027, 10, 20)

#: The names a refusal uses.
RULE_WORDS: dict[DayTradingRule, str] = {
    "pattern_day_trader": "the old pattern day trader rule",
    "intraday_margin": "the intraday margin standard",
    "none": "no day trading rule",
}


def rule_confirmed(profile: AccountProfile | None) -> bool:
    """The owner recorded which rule the broker applies."""
    return profile is not None and profile.day_trading_rule is not None


def day_trading_rule(profile: AccountProfile | None, on: date) -> DayTradingRule | None:
    """The day trading rule that holds for ``profile``'s account on ``on``
    (``None``: a cash account, or no account profile)."""
    if profile is None or profile.account_type != "margin":
        return None
    rule: DayTradingRule = profile.day_trading_rule or "pattern_day_trader"
    if rule == "pattern_day_trader" and on > PHASE_IN_ENDS:
        return "intraday_margin"
    return rule
