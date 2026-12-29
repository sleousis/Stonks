"""Follow-up chips after an answer (CHAT-CONV-17).

At most three short questions the person can tap to put in the composer
(a tap never sends). The first is always a checking prompt ("Show the data
behind this."), then up to two questions about what the answer was about,
picked from the tools it used. Every chip is a read: none proposes buying,
selling or drafting an order (ESMA paras 19-20), and a text that would read
like one is dropped even if a template is edited later.

A chip shown once in a conversation is never offered again there, tapped
or not, so the chips do not nag. Each set needs a checking prompt: once
every checking prompt was shown, the answer gets no chips at all.

The texts are fixed catalogue strings, so the console shows them in the
desk's language.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from stonks.assistant import catalog

#: At most this many chips under one answer.
MAX_CHIPS = 3
#: Words that would turn a chip into a trade nudge.
NUDGE = re.compile(
    r"\b(buy|buying|sell|selling|short|shorting|draft|drafting|order|orders|trade it)\b",
    re.IGNORECASE,
)

#: Checking prompts, one opens every set (in this order as they get used).
CHECKS: tuple[str, ...] = (
    "Show the data behind this.",
    "Where does each figure here come from?",
    "What could make this answer wrong?",
    "Which figures here are estimates?",
    "How fresh are the prices used here?",
    "What did you leave out of this answer?",
)

#: Questions about what the answer was about, by tool category.
TOPICS: dict[str, tuple[str, ...]] = {
    "portfolio": (
        "What drove the change in this portfolio?",
        "How concentrated is this portfolio?",
        "How does this portfolio compare with its benchmark?",
    ),
    "market": (
        "How has this moved over the last year?",
        "How does this compare with the wider market?",
    ),
    "strategies": (
        "How has this strategy done since it started?",
        "Which checks did this strategy pass or fail?",
    ),
    "lab": (
        "Which survival tests did this run pass or fail?",
        "How sensitive is this result to its settings?",
    ),
    "risk": (
        "Which of my limits is closest to being hit?",
        "What caused this stop?",
    ),
    "alerts": ("Which of my alerts fired this week?",),
    "journal": ("What did trading costs take from my results this month?",),
    "options": ("Explain the payoff of this structure in plain words.",),
    "studio": ("Explain each rule of this strategy in plain words.",),
}

#: Questions for any answer, when the tools give no topic or not enough.
GENERAL: tuple[str, ...] = (
    "Explain this in simpler words.",
    "What are the main risks here?",
    "What would change this picture?",
)

#: Default tools (no category of their own) and the topic they speak to.
_DEFAULT_TOPIC: dict[str, str] = {
    "get_portfolio": "portfolio",
    "list_portfolios": "portfolio",
    "get_pnl": "portfolio",
    "get_insights": "portfolio",
    "get_value_change": "portfolio",
    "list_fills": "journal",
    "list_orders": "journal",
    "search_instruments": "market",
    "get_bars": "market",
    "list_watchlists": "market",
    "list_strategies": "strategies",
    "get_strategy": "strategies",
    "list_trade_decisions": "strategies",
    "list_halts": "risk",
    "get_live_risk": "risk",
    "list_price_alerts": "alerts",
    "list_notifications": "alerts",
    "list_jobs": "lab",
    "wait_for_job": "lab",
}

#: Name parts that place a tool no list names.
_NAME_HINTS: tuple[tuple[str, str], ...] = (
    ("portfolio", "portfolio"),
    ("lab", "lab"),
    ("ledger", "lab"),
    ("backtest", "lab"),
    ("strateg", "strategies"),
    ("halt", "risk"),
    ("risk", "risk"),
    ("alert", "alerts"),
    ("option", "options"),
    ("price", "market"),
    ("quote", "market"),
    ("chart", "market"),
    ("bars", "market"),
)


@dataclass(frozen=True)
class FollowUp:
    kind: Literal["check", "topic"]
    text: str

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "text": self.text}


#: Tools that never set a topic: a suggested order is not a subject to dig
#: into from a chip (no chip leads toward a trade).
_NO_TOPIC: frozenset[str] = frozenset(catalog.ORDER_TOOLS)


def topic_of(tool: str) -> str | None:
    """The topic a tool's answer speaks to, or None."""
    if tool in _NO_TOPIC:
        return None
    if tool in _DEFAULT_TOPIC:
        return _DEFAULT_TOPIC[tool]
    category = catalog.category_of(tool)
    if category in TOPICS:
        return category
    for part, topic in _NAME_HINTS:
        if part in tool:
            return topic
    return None


def build_follow_ups(*, tools: Iterable[str], shown: Iterable[str]) -> list[FollowUp]:
    """The chips for one answer: a check first, then up to two topics from
    the tools it used (in the order used), then general questions. Nothing in
    ``shown`` (earlier chips of this conversation) comes back."""
    seen = {s.strip() for s in shown}

    def fresh(text: str) -> bool:
        return text not in seen and not NUDGE.search(text)

    check = next((c for c in CHECKS if fresh(c)), None)
    if check is None:
        return []
    out = [FollowUp("check", check)]
    topics: list[str] = []
    for tool in tools:
        topic = topic_of(tool)
        if topic is not None and topic not in topics:
            topics.append(topic)
    pool = [t for topic in topics for t in TOPICS.get(topic, ())] + list(GENERAL)
    for text in pool:
        if len(out) >= MAX_CHIPS:
            break
        if fresh(text) and all(f.text != text for f in out):
            out.append(FollowUp("topic", text))
    return out
