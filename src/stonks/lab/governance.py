"""Lab governance rules from the owner's decisions of 2026-12-06.

- **Hypothesis rule** (P1, REQ-LAB-RUN-12): a run that registers a strategy
  and every sweep carry a hypothesis of at least 20 characters and a
  premortem. Other runs may leave both empty.
- **Request limits** (REQ-LAB-PERF-1, REQ-LAB-SWEEP-6): at most 1,000
  tickers and 30 years of daily bars (2 years intraday) per run, and at
  most 50 strategies and 500 tickers per sweep, refused in words before
  any job starts. A rank test, and a backtest or lab run of a strategy that
  ranks its whole universe (:func:`ranks_universe`), takes 5,000 tickers on
  daily bars (owner LEAD8).
- **Fairness cap** (REQ-LAB-PAR-5): each person runs at most 2 lab jobs and
  queues at most 10 more; admins are exempt (``app/lab_fairness.py``).
- **Lockbox** (P7, REQ-LAB-DATA-12): the last 12 months before today are
  kept back from lab runs and sweeps; only an admin opens them, with a
  reason (``app/lab_lockbox.py``).

``[lab.limits]``, ``[lab.fairness]`` and ``[lab.lockbox]`` hold the numbers.
Everything here is pure: no state, no lake.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "LAB_JOB_KINDS",
    "MIN_HYPOTHESIS_CHARS",
    "LabFairnessSettings",
    "LabLimitSettings",
    "LockboxSettings",
    "check_request_limits",
    "check_sweep_limits",
    "hypothesis_problem",
    "lockbox_start",
    "ranks_universe",
    "says_too_little",
]

#: Job kinds that count as lab work (backtests, lab runs, sweeps): the
#: per-person quotas and the fairness cap count these.
LAB_JOB_KINDS: tuple[str, ...] = (
    "backtest",
    "lab_run",
    "lab_sweep",
    "studio_backtest",
    "studio_lab_run",
    "studio_lockbox",
    "options_backtest",
)

#: P1: a hypothesis shorter than this says nothing (REQ-LAB-RUN-12).
MIN_HYPOTHESIS_CHARS = 20

_DAYS_PER_YEAR = 365.25


class LabLimitSettings(BaseModel):
    """``[lab.limits]``: the largest request the lab takes (owner LAB8)."""

    model_config = ConfigDict(extra="forbid")

    #: Tickers in one lab run or backtest.
    max_tickers: int = Field(default=1_000, ge=1, le=1_000_000)
    #: Tickers in one rank test, or in one run or backtest of a strategy that
    #: ranks its universe, on daily bars (owner LEAD8).
    max_ranking_tickers: int = Field(default=5_000, ge=1, le=1_000_000)
    #: Longest window of daily (or longer) bars, in years.
    max_window_years_daily: float = Field(default=30.0, gt=0, le=200)
    #: Longest window of intraday bars, in years.
    max_window_years_intraday: float = Field(default=2.0, gt=0, le=200)
    #: Strategies in one sweep.
    max_sweep_strategies: int = Field(default=50, ge=1, le=10_000)
    #: Tickers in one sweep's basket.
    max_sweep_tickers: int = Field(default=500, ge=1, le=1_000_000)


class LabFairnessSettings(BaseModel):
    """``[lab.fairness]``: lab jobs one person may run and queue at once
    (owner LAB3). Admins, service accounts and ownerless jobs are exempt."""

    model_config = ConfigDict(extra="forbid")

    #: Lab jobs of one person that run at the same time; more wait queued.
    max_running: int = Field(default=2, ge=1, le=1_000)
    #: Lab jobs of one person waiting to start; one more is refused.
    max_queued: int = Field(default=10, ge=0, le=10_000)


class LockboxSettings(BaseModel):
    """``[lab.lockbox]``: the final holdout window per strategy class
    (owner LAB2). ``months = 0`` turns the lockbox off."""

    model_config = ConfigDict(extra="forbid")

    #: The lockbox is this many months before today.
    months: int = Field(default=12, ge=0, le=120)


def says_too_little(hypothesis: str | None) -> bool:
    """Whether a hypothesis is missing or too short to say anything (P1)."""
    return len((hypothesis or "").strip()) < MIN_HYPOTHESIS_CHARS


def hypothesis_problem(hypothesis: str | None, premortem: str | None) -> str | None:
    """Why a hypothesis and premortem fail the P1 rule, or ``None``."""
    if says_too_little(hypothesis):
        return (
            f"write a hypothesis of at least {MIN_HYPOTHESIS_CHARS} characters: what edge the "
            "strategy exploits and who pays for it (P1). A run that registers a strategy and "
            "every sweep need one"
        )
    if not (premortem or "").strip():
        return (
            "write a premortem: how the strategy is expected to fail (P1). A run that registers "
            "a strategy and every sweep need one"
        )
    return None


def ranks_universe(strategy: Any) -> bool:
    """Whether ``strategy`` (a class or an instance) says it ranks its whole
    universe, so a run of it is a ranking backtest (owner LEAD8)."""
    return bool(getattr(strategy, "ranks_universe", False))


def _years(days: int) -> str:
    years = days / _DAYS_PER_YEAR
    return f"{years:.0f}" if abs(years - round(years)) < 0.05 else f"{years:.1f}"


def check_request_limits(
    limits: LabLimitSettings,
    *,
    intraday: bool,
    start: date,
    end: date,
    n_tickers: int,
    ranking: bool = False,
) -> None:
    """Raise ``ValueError`` with a plain reason when a run or backtest asks
    for more tickers or a longer window than ``limits`` allow. ``ranking``: a
    rank test or a ranking backtest, which takes more tickers on daily bars."""
    wide = ranking and not intraday
    most = max(limits.max_tickers, limits.max_ranking_tickers) if wide else limits.max_tickers
    if n_tickers > most:
        what = "a rank test or a ranking backtest" if wide else "a lab run or backtest"
        hint = " (more names are for daily bars only)" if ranking and intraday else ""
        raise ValueError(
            f"{n_tickers:,} tickers is more than the {most:,} {what} takes{hint}: "
            "pick a smaller universe or split the run"
        )
    years = limits.max_window_years_intraday if intraday else limits.max_window_years_daily
    longest = int(years * _DAYS_PER_YEAR)
    if (end - start).days > longest:
        kind = "intraday" if intraday else "daily"
        raise ValueError(
            f"the window from {start} to {end} is longer than the {_years(longest)} years of "
            f"{kind} bars a run takes: shorten it"
        )


def check_sweep_limits(limits: LabLimitSettings, *, n_strategies: int, n_tickers: int) -> None:
    """Raise ``ValueError`` when a sweep names too many strategies or tickers."""
    if n_strategies > limits.max_sweep_strategies:
        raise ValueError(
            f"{n_strategies} strategies is more than the {limits.max_sweep_strategies} a sweep "
            "takes: name fewer in strategies, or exclude some"
        )
    if n_tickers > limits.max_sweep_tickers:
        raise ValueError(
            f"{n_tickers:,} tickers is more than the {limits.max_sweep_tickers:,} a sweep takes: "
            "pick a smaller basket"
        )


def lockbox_start(today: date, months: int) -> date | None:
    """The first day of the lockbox (``months`` before ``today``), or
    ``None`` when the lockbox is off."""
    return None if months <= 0 else add_months(today, -months)


def add_months(day: date, months: int) -> date:
    """``day`` moved by ``months``, on the month's last day when it has no
    such day (31 March minus one month: the last day of February)."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    number = day.day
    while True:
        try:
            return date(year, month + 1, number)
        except ValueError:
            number -= 1
