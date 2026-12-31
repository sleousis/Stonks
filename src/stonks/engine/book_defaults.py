"""The intraday limits every engine book runs under (REQ-LEAD-INTRA-3).

An intraday book decides every minute, so one bad hour can do what a daily
book does in a month. The four intraday rules are therefore always on for a
book, with the limits below:

- it buys nothing new once it is 2% under its high of the session, and
  sends nothing new at all at 3% (the one-day limit of a daily book),
- openings are half size from 1% under the day's high,
- it opens nothing on a ticker whose last bar is older than 3 minutes,
- it sends at most 30 orders a minute and 300 a day.

An admin's ``[production.risk.rules.intraday_*]`` value takes the place of
the default, but cannot turn a rule off for a book. On top of that an
owner's, a portfolio's, a follow's and the book's own limits only tighten
(P28, ``production.rules.settings.tighter_rule_settings``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from stonks.production.rules.settings import RuleSettings, tighter_rule_settings

if TYPE_CHECKING:
    from stonks.config import RiskPolicy

#: Minutes of the longest US session: the loss is measured from the
#: session's high, not from the last few minutes.
SESSION_MINUTES = 390
#: The fall from the session's high that stops every new order.
HARD_LOSS = 0.03

DEFAULTS: dict[str, dict[str, Any]] = {
    "intraday_loss_limit": {
        "max_loss": 0.02,
        "hard_loss": HARD_LOSS,
        "window_minutes": SESSION_MINUTES,
    },
    "intraday_drawdown": {"schedule": ((0.01, 0.5),)},
    "intraday_stale_data": {"max_bar_age_seconds": 180},
    "intraday_order_rate": {"max_orders_per_minute": 30, "max_orders_per_day": 300},
}


def with_intraday_defaults(risk: RiskPolicy) -> RiskPolicy:
    """``risk`` with each intraday limit that is off set to its default."""
    rules = risk.rules
    updates: dict[str, Any] = {}
    for name, defaults in DEFAULTS.items():
        current = getattr(rules, name)
        missing = {
            field: value
            for field, value in defaults.items()
            if getattr(current, field) is None
            # the window goes with the default loss, not with an admin's own
            or (field == "window_minutes" and not current.active)
        }
        if missing:
            updates[name] = type(current).model_validate({**current.model_dump(), **missing})
    if not updates:
        return risk
    return risk.model_copy(update={"rules": rules.model_copy(update=updates)})


def tightened(risk: RiskPolicy, loss_limit: float | None, close_at_limit: bool) -> RiskPolicy:
    """``risk`` under a book's own daily loss limit: at ``loss_limit`` under
    the session's high nothing new is sent, and with ``close_at_limit`` every
    position is closed too. A limit looser than the rules' changes nothing."""
    own: dict[str, Any] = {}
    if loss_limit is not None:
        own = {
            "max_loss": loss_limit,
            "hard_loss": loss_limit,
            "window_minutes": SESSION_MINUTES,
        }
    if close_at_limit:
        own["flatten"] = True
    if not own:
        return risk
    override = RuleSettings.model_validate({"intraday_loss_limit": own})
    return risk.model_copy(update={"rules": tighter_rule_settings(risk.rules, override)})
