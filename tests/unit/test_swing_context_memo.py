"""The investments_swing context memo shares one universe tuple per run
(incident 2026-12-08: every key held its own copy of the universe)."""

from __future__ import annotations

from datetime import datetime

from stonks.strategies.examples.investments_swing import InvestmentsSwing


class _Lake:
    """Any weakly referenceable lake works as a memo scope."""


def test_context_keys_share_one_universe_tuple():
    strategy = InvestmentsSwing({})
    lake = _Lake()
    names = [f"T{i}.US" for i in range(50)]
    for day in range(1, 6):
        at = datetime(2026, 1, day)
        strategy._memoized(lake, ("ranks", at, tuple(names)), dict)
        strategy._memoized(lake, ("regime", at, tuple(names)), dict)
    keys = next(iter(strategy._context.values()))
    universes = {id(k[2]) for k in keys}
    assert len(keys) == 10
    assert len(universes) == 1


def test_context_memo_hits_with_an_equal_universe():
    strategy = InvestmentsSwing({})
    lake = _Lake()
    calls = []
    at = datetime(2026, 1, 2)
    for _ in range(3):
        strategy._memoized(lake, ("ranks", at, ("A.US", "B.US")), lambda: calls.append(1))
    assert len(calls) == 1
