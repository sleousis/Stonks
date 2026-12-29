"""How old an FX rate may be before it stops measuring a limit (REQ-EXEC-SAFE-14).

A live cap or the owner's allocation is compared in the book's currency. A
rate from last week can be off by more than the cap's own margin, so a rate
older than :data:`MAX_RATE_AGE` trading days is treated like a missing one:
nothing opens on it and the pair is named. Valuing a holding still uses the
latest rate there is, however old (``fx/rates.py``).

The currency market trades every weekday except 25 December and 1 January.
"""

from __future__ import annotations

from datetime import date, timedelta

from stonks.fx.rates import FxRates, normalize_currency

__all__ = ["MAX_RATE_AGE", "convert_fresh", "pair_problem", "rate_age"]

#: Trading days a rate may be behind the decision day.
MAX_RATE_AGE = 1


def _trades(day: date) -> bool:
    return day.weekday() < 5 and (day.month, day.day) not in ((1, 1), (12, 25))


def rate_age(rate_day: date, on: date) -> int:
    """Trading days after ``rate_day`` up to and including ``on``: Friday's
    rate is 1 old on Monday and 0 old on Sunday."""
    span = (on - rate_day).days
    return sum(_trades(rate_day + timedelta(days=i)) for i in range(1, span + 1))


def pair_problem(
    rates: FxRates, source: str, target: str, on: date, *, max_age: int = MAX_RATE_AGE
) -> str | None:
    """Why ``source`` cannot be compared in ``target`` on ``on``: no rate, or
    one more than ``max_age`` trading days old. ``None`` when it can."""
    src, dst = normalize_currency(source)[0], normalize_currency(target)[0]
    if src == dst:
        return None
    day = rates.rate_day(source, target, on)
    if day is None:
        return f"no FX rate from {source} to {target} on or before {on.isoformat()}"
    if rate_age(day, on) <= max_age:
        return None
    return stale_words(source, target, day, max_age)


def convert_fresh(
    rates: FxRates | None, amount: float, source: str, target: str, on: date
) -> tuple[float | None, str | None]:
    """``(amount in target, None)``, or ``(None, why)`` when no rate gives it
    or only one too old to measure a limit with. ``rates=None``: none could
    be read, so only an amount already in ``target`` has a value."""
    known = rates if rates is not None else FxRates([])
    problem = pair_problem(known, source, target, on)
    if problem is not None:
        return None, problem
    return known.convert(amount, source, target, on), None


def stale_words(source: str, target: str, day: date, max_age: int = MAX_RATE_AGE) -> str:
    days = "trading day" if max_age == 1 else "trading days"
    return (
        f"the FX rate from {source} to {target} is from {day.isoformat()}, "
        f"more than {max_age} {days} old"
    )
