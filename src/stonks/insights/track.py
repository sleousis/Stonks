"""How a result reads against what its test suggested (REQ-LEAD-GAP-3) and
whether it is proof yet (REQ-LEAD-GAP-4).

**One phrase, one rule.** A result is ``on_track``, ``below_test`` or
``too_early``, by :func:`track_verdict`. The go-live check
(:mod:`stonks.production.golive`, its checklist), the real-money record
(:mod:`stonks.app.live_record`) and the reports call this one function, so
the words never disagree:

- **Too early to tell** while the result covers fewer sessions than
  ``min_sessions``, or there is nothing to compare it with;
- **Below what its test suggested** when its return over the period is
  under the low end of the test's yearly range carried over the same span,
  or its worst drop is deeper than the test's worst expected drop;
- **On track** otherwise.

**Proof.** A result is proof that the strategy earns more than nothing
only once it covers the minimum track record at its own Sharpe ratio for
95% confidence (P8, P39, Bailey and Lopez de Prado). Until then it says
Not proof yet. A Sharpe ratio of zero or below never becomes proof. At a
yearly Sharpe ratio of 1 it takes about 2.7 years of sessions.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from stonks.stats.sharpe import min_trl, return_moments

TrackPhrase = Literal["on_track", "below_test", "too_early"]

#: The words of each phrase, as the console, the reports and the alerts say it.
PHRASE_WORDS: dict[TrackPhrase, str] = {
    "on_track": "On track",
    "below_test": "Below what its test suggested",
    "too_early": "Too early to tell",
}
#: Sessions in a year, to carry a yearly range over a span of sessions.
SESSIONS_PER_YEAR = 252


@dataclass(frozen=True)
class TrackVerdict:
    phrase: TrackPhrase
    #: Why, in one sentence.
    reason: str

    @property
    def words(self) -> str:
        return PHRASE_WORDS[self.phrase]


def over_sessions(yearly: float, sessions: int) -> float | None:
    """A yearly return carried over ``sessions`` sessions (compounded)."""
    if yearly <= -1.0 or sessions < 0:
        return None
    return float((1.0 + yearly) ** (sessions / SESSIONS_PER_YEAR) - 1.0)


def track_verdict(
    *,
    sessions: int,
    min_sessions: int,
    result: float | None,
    expected_low: float | None,
    worst_drop: float | None = None,
    expected_worst_drop: float | None = None,
) -> TrackVerdict:
    """The one rule. ``result``: the return over the ``sessions`` covered.
    ``expected_low``: the low end of the test's yearly return range.
    Drops are positive fractions (0.12 is a 12% fall)."""
    if sessions < min_sessions:
        return TrackVerdict(
            "too_early", f"{sessions} of the {min_sessions} sessions needed to compare"
        )
    if result is None or expected_low is None:
        return TrackVerdict("too_early", "nothing from the test to compare with")
    if (
        worst_drop is not None
        and expected_worst_drop is not None
        and abs(worst_drop) > abs(expected_worst_drop)
    ):
        return TrackVerdict(
            "below_test",
            f"its worst drop of {abs(worst_drop):.1%} is deeper than the"
            f" {abs(expected_worst_drop):.1%} its test expected",
        )
    floor = over_sessions(expected_low, sessions)
    if floor is not None and result < floor:
        return TrackVerdict(
            "below_test",
            f"{result:+.1%} over {sessions} sessions, under the {floor:+.1%} its test's"
            " low end gives",
        )
    return TrackVerdict("on_track", f"{result:+.1%} over {sessions} sessions, within its test")


@dataclass(frozen=True)
class Proof:
    sessions: int
    #: Sessions needed at the result's own Sharpe ratio for 95% confidence
    #: that it is above zero (``None``: no number of sessions is enough,
    #: the Sharpe ratio is zero or below or there are too few returns).
    needed: int | None
    #: The result's own yearly Sharpe ratio (``None``: too few returns).
    sharpe: float | None

    @property
    def proven(self) -> bool:
        return self.needed is not None and self.sessions >= self.needed

    @property
    def words(self) -> str:
        return "Proof" if self.proven else "Not proof yet"


def proof(returns: Sequence[float], *, alpha: float = 0.05) -> Proof:
    """Whether the session returns are proof the strategy earns more than
    nothing, at their own Sharpe ratio, skew and fat tails."""
    r = np.asarray([x for x in returns if x is not None and math.isfinite(x)], dtype=float)
    moments = return_moments(r)
    if moments.n < 3:
        return Proof(sessions=int(r.size), needed=None, sharpe=None)
    yearly = moments.sharpe * math.sqrt(SESSIONS_PER_YEAR)
    trl = min_trl(moments.sharpe, 0.0, moments.skew, moments.kurt, alpha=alpha)
    needed = None if math.isinf(trl) or math.isnan(trl) else math.ceil(trl)
    return Proof(sessions=moments.n, needed=needed, sharpe=yearly)


def sessions_needed(yearly_sharpe: float, *, alpha: float = 0.05) -> int | None:
    """Sessions needed at a yearly Sharpe ratio with normal returns."""
    if yearly_sharpe <= 0:
        return None
    return math.ceil(
        min_trl(yearly_sharpe / math.sqrt(SESSIONS_PER_YEAR), 0.0, 0.0, 3.0, alpha=alpha)
    )
