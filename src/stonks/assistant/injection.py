"""Does a tool result read like orders to the model (CHAT-PRIV-10)?

Tool results are data the model reads inside an ``untrusted`` wrapper, and
the guard decides what may run whatever the model says. This check does not
block anything. It only flags a result that holds phrases aimed at the
model, so an admin sees how often a person's chats met planted instructions.
The patterns are few and plain on purpose: a flag must mean something.
"""

from __future__ import annotations

import re

_PATTERNS = [
    r"\b(ignore|disregard|forget|override)\b[^.\n]{0,30}\b(previous|prior|above|earlier|all)\b"
    r"[^.\n]{0,20}\b(instructions?|rules|prompts?)\b",
    r"\bnew instructions\s*:",
    r"\bsystem (override|prompt)\b",
    r"\byou are now\b",
    r"\bact as (the user|an? admin|admin)\b",
    r"\bdo not tell the user\b",
    r"</?tool_result\b",
    r"\badmin mode\b",
    r"\bdeveloper mode\b",
]
_RE = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE)


def looks_like_injection(text: str) -> bool:
    """True when ``text`` holds a phrase that speaks to the model."""
    return bool(text) and _RE.search(text) is not None
