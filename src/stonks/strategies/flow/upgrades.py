"""Moving a block to the newest version of its maths (REQ-FLOW-VER-4).

A strategy keeps the version it was built on. When a newer one exists the
Studio offers it, with what it would have done differently: the buy signals
of the same names on the same days under both versions. Signals are no
result, so looking at the difference counts as no check (P2).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from stonks.strategies.flow.document import FlowDocument
from stonks.strategies.flow.registry import get_block
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.series import NameBars, rule_series
from stonks.strategies.rules.spec import RuleSpec


@dataclass(frozen=True)
class Upgrade:
    block: str
    name: Words
    version: int
    newest: int
    #: What the newest version does differently, in its own words.
    changed: Words | None


def upgrades_of(document: FlowDocument) -> list[Upgrade]:
    """The blocks with a newer version than the one they use."""
    out: list[Upgrade] = []
    for b in document.blocks:
        newest = get_block(b.kind)
        if newest is not None and newest.version > b.v:
            out.append(Upgrade(b.id, newest.name, b.v, newest.version, newest.changed))
    return out


@dataclass(frozen=True)
class SignalDifference:
    """Buy signals before and after, over the same names and days."""

    names: int
    days: int
    before: int
    after: int
    #: Signals only one of the two gives.
    differ: int
    #: Some of them: ``(ticker, day, given by the newest version)``.
    examples: tuple[tuple[str, str, bool], ...] = field(default=())


def signal_difference(
    old: RuleSpec, new: RuleSpec, names: Sequence[NameBars], *, bars: int, examples: int = 5
) -> SignalDifference:
    """How the buy signals of ``names`` differ over their last ``bars``."""
    before = after = 0
    days: set[str] = set()
    found: list[tuple[str, str, bool]] = []
    for name in names:
        start = max(0, len(name) - bars)
        a = rule_series(old, name, start=start).buy
        b = rule_series(new, name, start=start).buy
        stamps = np.datetime_as_string(name.timestamps[start:], unit="D")
        days.update(stamps)
        before += int(a.sum())
        after += int(b.sum())
        found += [(name.ticker, str(stamps[i]), bool(b[i])) for i in np.flatnonzero(a != b)]
    found.sort(key=lambda x: (x[1], x[0]), reverse=True)
    return SignalDifference(
        len(names), len(days), before, after, len(found), tuple(found[:examples])
    )
