"""``rule`` universes: point-in-time filters evaluated on the lake.

At each rebalance date between ``start`` and ``end`` (default: the refresh
date) the filters of :class:`~stonks.lab.universe.UniverseRule` pick the
members from what the lake knew on that date: listed and not yet
delisted, average daily dollar volume, last price, asset class, sector
and exchange. The spec is a screen (:mod:`stonks.screener`), so metric
bounds, an order and a top N apply on each date too. A name is a member
from the rebalance date it qualified on until the next rebalance date it
failed. The rule reads only bars and
instrument rows already in the lake, so ingest (or ensure) the candidate
data first.

Only real rebalance dates are evaluated: a refresh between two of them
changes nothing. An open-ended rule (no ``end``) keeps the members it
stored and evaluates only the rebalance dates after the last one it
evaluated, so a refresh only appends and never rewrites the past. A
changed rule, or one that has matched nothing so far, is evaluated again
from its start.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Literal, Self

from pydantic import model_validator

from stonks.screener.engine import screen_tickers
from stonks.screener.spec import ScreenSpec
from stonks.universes.base import (
    Materialized,
    MembershipSpan,
    RefreshContext,
    StoredMembership,
    UniverseProvider,
)

Rebalance = Literal["weekly", "monthly", "quarterly"]


class RuleSpec(ScreenSpec):
    """A screen (:class:`~stonks.screener.spec.ScreenSpec`: the rule's
    filters, metric bounds, an order and a top N) run at each rebalance
    date from ``start`` to ``end``."""

    rebalance: Rebalance = "monthly"
    start: date
    end: date | None = None

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.end is not None and self.end < self.start:
            raise ValueError("end must be on or after start")
        return self


def rebalance_dates(start: date, end: date, every: Rebalance) -> list[date]:
    """``start``, then the first day of each week (Monday), month or
    quarter after it, up to ``end``. ``end`` itself is no rebalance date
    unless it falls on one: a refresh between two rebalance dates must not
    rank the names again."""
    out = [start]
    if every == "weekly":
        day = start + timedelta(days=7 - start.weekday())
        while day <= end:
            out.append(day)
            day += timedelta(days=7)
    else:
        step = 1 if every == "monthly" else 3
        month = start.month - 1
        if every == "quarterly":
            month -= month % 3
        year = start.year
        while True:
            month += step
            year, month = year + month // 12, month % 12
            day = date(year, month + 1, 1)
            if day > end:
                break
            out.append(day)
    return out


class RuleProvider(UniverseProvider):
    kind = "rule"
    spec_model = RuleSpec

    def materialize(self, spec: RuleSpec, ctx: RefreshContext) -> Materialized:
        end = spec.end or ctx.as_of
        if end < spec.start:
            raise ValueError(f"the rule starts on {spec.start}, after the refresh date {end}")
        dates = rebalance_dates(spec.start, end, spec.rebalance)
        # the last evaluation holds through ``end``; open ended without one
        close = end + timedelta(days=1) if spec.end is not None else None
        opened: dict[str, date] = {}
        spans: list[MembershipSpan] = []
        kept = _kept(ctx.previous, dates) if spec.end is None else None
        if kept is not None:
            spans = [s for s in kept.spans if s.end_date is not None]
            opened = {s.ticker: s.start_date for s in kept.spans if s.end_date is None}
            dates = [d for d in dates if d > kept.through]
            if not dates:
                return Materialized(spans=list(kept.spans), rebalanced_through=kept.through)
        for day in dates:
            try:
                members = set(screen_tickers(ctx.lake, spec, day))
            except KeyError as exc:  # the screen's universe_id is not stored
                raise ValueError(str(exc.args[0]) if exc.args else str(exc)) from None
            for ticker in [t for t in opened if t not in members]:
                spans.append(MembershipSpan(ticker, opened.pop(ticker), day))
            for ticker in members:
                opened.setdefault(ticker, day)
        spans += [MembershipSpan(t, start, close) for t, start in opened.items()]
        warnings = [] if spans else ["the rule matched no instrument on any rebalance date"]
        through = dates[-1] if spec.end is None else None
        return Materialized(spans=spans, warnings=warnings, rebalanced_through=through)


def _kept(previous: StoredMembership | None, dates: list[date]) -> StoredMembership | None:
    """``previous`` when it can be kept as it is: evaluated through one of
    ``dates``, with every span starting and ending on a rebalance date up
    to it. Members stored before this rule existed do not pass, so they
    are evaluated again once. Neither does an empty universe: it has no
    past to keep, and its candidates' data may have arrived since."""
    if previous is None or not previous.spans or previous.through not in dates:
        return None
    done = {d for d in dates if d <= previous.through}
    for span in previous.spans:
        if span.start_date not in done or (span.end_date is not None and span.end_date not in done):
            return None
    return previous
