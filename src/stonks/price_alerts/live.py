"""Price alerts on live prices (REQ-LEAD-LIVE-1).

While the app streams prices, the key holder's alerts are checked against
the latest price every few seconds in market hours, with the same rules as
the daily check (:func:`~stonks.price_alerts.evaluate.check`). The daily
check after the close still runs for everyone: it sees the official close
even when a rule saw a live price that day.

Other people's alerts keep the daily check (LEAD7, ``streaming.access``).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Protocol

from stonks.logging import get_logger
from stonks.price_alerts.evaluate import (
    HISTORY_PAD_DAYS,
    AlertRule,
    Firing,
    Observation,
    Publish,
    check,
    last_seen,
    load_history,
    load_rules,
    settle_observation,
    split_factors,
)
from stonks.store.corporate_actions import LakeCorporateActions
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

_log = get_logger("stonks.price_alerts.live")

Closes = list[tuple[date, float]]


class LiveQuote(Protocol):
    @property
    def ticker(self) -> str: ...

    @property
    def price(self) -> float: ...

    @property
    def at(self) -> datetime: ...


@dataclass(frozen=True)
class _Past:
    """A ticker's daily closes before today in today's share terms."""

    closes: Closes
    #: What a price of a day is divided by to be in today's share terms.
    factor: Callable[[date], float]


@dataclass
class _DayHistory:
    day: date
    past: dict[str, _Past]


class LivePriceAlerts:
    """Checks the rules of ``people`` on live prices. The daily closes a
    rule needs are read once a day per ticker."""

    def __init__(
        self,
        open_state: Callable[[], AbstractContextManager[SqliteState]],
        open_lake: Callable[[], AbstractContextManager[DuckDBLake]],
        publisher: Callable[[SqliteState], Publish],
    ) -> None:
        self._open_state = open_state
        self._open_lake = open_lake
        self._publisher = publisher
        self._history: _DayHistory | None = None

    def run(
        self, prices: Sequence[LiveQuote], people: Collection[str], now: datetime
    ) -> list[Firing]:
        """Check every rule of ``people`` on ``prices``. Returns what fired."""
        latest = {p.ticker: p for p in prices}
        if not latest or not people:
            return []
        today = now.astimezone(UTC).date()
        with self._open_state() as state:
            rules = [
                r
                for r in load_rules(state, today)
                if r.owner_id in people and any(t in latest for t in r.tickers)
            ]
            if not rules:
                return []
            past = self._past(rules, latest, today)
            seen = last_seen(state)
            publish = self._publisher(state)
            fired: list[Firing] = []
            for rule in rules:
                for ticker in rule.tickers:
                    quote = latest.get(ticker)
                    if quote is None:
                        continue
                    observation = Observation(
                        ticker, quote.at.astimezone(UTC).isoformat(timespec="seconds"), quote.price
                    )
                    last = seen.get((rule.id, ticker))
                    if last is not None and last[1] >= observation.observed_at:
                        continue
                    if last is not None:
                        factor = past[ticker].factor(date.fromisoformat(last[1][:10]))
                        last = (last[0] / factor, last[1])
                    firing = self._check(rule, observation, last, past[ticker].closes, today)
                    out = settle_observation(state, rule, observation, firing, publish, now)
                    if out.fired and firing is not None:
                        fired.append(firing)
            if fired:
                _log.info("price_alerts.live", fired=len(fired))
            return fired

    @staticmethod
    def _check(
        rule: AlertRule,
        observation: Observation,
        last: tuple[float, str] | None,
        before: Closes,
        today: date,
    ) -> Firing | None:
        previous = last[0] if last is not None else (before[-1][1] if before else None)
        if (
            rule.condition == "moves_pct"
            and last is not None
            and last[1][:10] == today.isoformat()
            and check(
                rule,
                Observation(observation.ticker, last[1], last[0]),
                previous_price=None,
                history=[*before, (today, last[0])],
            )
        ):
            return None  # that large at the last look today too: it fired then
        return check(
            rule,
            observation,
            previous_price=previous,
            history=[*before, (today, observation.price)],
        )

    def _past(
        self, rules: Sequence[AlertRule], latest: Mapping[str, LiveQuote], today: date
    ) -> dict[str, _Past]:
        cached = self._history
        if cached is None or cached.day != today:
            cached = self._history = _DayHistory(today, {})
        tickers = {t for r in rules for t in r.tickers if t in latest}
        missing = sorted(tickers - set(cached.past))
        if missing:
            longest = max((r.window_days or 0 for r in rules), default=0)
            days = max(longest, 365) + HISTORY_PAD_DAYS
            with self._open_lake() as lake:
                found = load_history(lake, missing, today, days)
                splits = LakeCorporateActions(lake).load(missing)
            for ticker in missing:
                factor = split_factors(splits.for_ticker(ticker), today)
                closes = [(d, c / factor(d)) for d, c in found.get(ticker, []) if d < today]
                cached.past[ticker] = _Past(closes, factor)
        return cached.past
