"""A strategy in plain words (REQ-STRAT-WRAP-6).

:func:`strategy_words` reads a chain of wrappers from the inside out:
"Momentum, only when the market is above its 200-day average". Each wrapper
says its own part (``InnerStrategyWrapper.clause_words``), so a new one
needs no change here.
"""

from __future__ import annotations

from typing import Any

__all__ = ["plain_title", "strategy_words"]


def plain_title(cls: type) -> str:
    """A plain name for ``cls``: its ``title``, else its id in words."""
    title = getattr(cls, "title", "")
    if isinstance(title, str) and title.strip():
        return title.strip()
    words = str(getattr(cls, "id", cls.__name__)).replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def strategy_words(strategy: Any) -> str:
    """The wrapper chain around ``strategy``'s innermost strategy in words,
    or ``""`` when nothing is wrapped."""
    from stonks.strategies._wrapping import InnerStrategyWrapper

    clauses: list[str] = []
    while isinstance(strategy, InnerStrategyWrapper):
        clauses.append(strategy.clause_words())
        strategy = strategy.inner
    if not clauses:
        return ""
    return ", ".join([plain_title(type(strategy)), *reversed(clauses)])
