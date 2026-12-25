"""When the market filter of rules held back new buys (REQ-STRAT-STUDIO-21).

``RuleStrategy.regime_shut`` asks the signs of a regime gate at each decision
of a backtest or a trading run. The Studio shows two years of decisions at
once, so :func:`signs_showing` asks the same signs the same question for many
bars, each through the point-in-time view a backtest reads on that bar. There
is one source of truth, and a step to another day asks only for the days it
has not seen.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.features.regime_conditions import (
    ConditionContext,
    MacroCondition,
    RegimeCondition,
    build_condition,
)
from stonks.strategies.rules.spec import RegimeGate

__all__ = ["NO_FILTER", "GateDays", "showing", "signs_showing"]


@dataclass(frozen=True)
class GateDays:
    """What a market filter said over the bars shown."""

    #: The bars on which it held back new buys.
    shut: frozenset[np.datetime64] = frozenset()
    #: The signs that showed on the last bar, as the gate writes them.
    signs: tuple[Mapping[str, Any], ...] = ()


#: Rules with no market filter: every new buy may go ahead.
NO_FILTER = GateDays()


def showing(signs: Sequence[RegimeCondition], as_of: Any, ctx: ConditionContext) -> tuple[int, ...]:
    """The places of the signs that show at a decision on ``as_of``. One that
    cannot be judged (no data, too little history) does not show."""
    return tuple(i for i, sign in enumerate(signs) if sign.triggered(as_of, ctx))


def signs_showing(
    gate: RegimeGate, lake: Any, bars: Iterable[np.datetime64], interval: Interval
) -> dict[np.datetime64, tuple[int, ...]]:
    """:func:`showing` for a decision on each of ``bars``."""
    from stonks.store.pit import WHOLE_LAKE, PitSession
    from stonks.strategies._common import decision_interval, session_bar_cache

    stamps = list(bars)
    if not stamps:
        return {}
    signs = [build_condition(c) for c in gate.conditions]
    first = min(stamps).astype("datetime64[us]").item().date()
    session = PitSession(_since(lake, signs, first), listed=WHOLE_LAKE)
    cache = session_bar_cache(session)
    out: dict[np.datetime64, tuple[int, ...]] = {}
    with decision_interval(interval):
        for stamp in stamps:
            as_of: datetime = stamp.astype("datetime64[us]").item()
            view = session.at(as_of, decision_interval=interval)
            out[stamp] = showing(signs, as_of, ConditionContext(view, bars=cache.clamped(view)))
    return out


def _since(lake: Any, signs: Sequence[RegimeCondition], first: date) -> Any:
    """``lake`` with only the macro prints a decision from ``first`` on can
    read. A level older than its sign allows counts as none, so the prints
    before that change no answer, and thirty years of them are left out."""
    macro = [s for s in signs if isinstance(s, MacroCondition)]
    if (
        not macro
        or any(s.transform != "level" for s in macro)
        or not callable(getattr(lake, "get_macro_series_versions", None))
    ):
        return lake
    reach = max(s.max_staleness_days + s.publication_lag_days for s in macro)
    return _RecentMacro(lake, first - timedelta(days=reach + 366))


class _RecentMacro:
    """A lake whose macro series start at ``since``."""

    def __init__(self, lake: Any, since: date) -> None:
        self._lake = lake
        self._since = since

    def __getattr__(self, name: str) -> Any:
        return getattr(self._lake, name)

    def get_macro_series_versions(self, *args: Any, **kwargs: Any) -> pd.DataFrame:
        frame = self._lake.get_macro_series_versions(*args, **kwargs)
        recent = pd.to_datetime(frame["observation_date"]) >= pd.Timestamp(self._since)
        return frame.loc[recent].reset_index(drop=True)
