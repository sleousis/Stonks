"""Server checks of the agentic chat that read the state (design section 12).

- :func:`across_users`: an admin's assistant reaches another person's
  portfolio only when the admin named that person in their own message, and
  every such call is flagged in the tool audit (CHAT-SAFE-9).
- :func:`chat_halts`: the halts that cover the person now (global or on all
  their books), for the chat's red halt line and status (CHAT-SAFE-7).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from typing import Any

from stonks.app.assistant_views import AssistantHaltView
from stonks.app.context import AppContext
from stonks.production.halts import active_halts
from stonks.store.state import SqliteState

#: The refusal when an admin's turn reaches a book the admin did not name.
NOT_NAMED = (
    "Not run: that portfolio belongs to another person. The assistant acts across users"
    " only when you name that person (their name or email) in your own message."
)

#: The words a halt line starts with, by kind.
_KIND_WORDS = {
    "kill": "Stop trading",
    "operational": "Operational halt",
    "day_loss": "Circuit breaker",
    "week_loss": "Circuit breaker",
    "month_loss": "Circuit breaker",
    "drawdown": "Circuit breaker",
    "intraday_loss": "Circuit breaker",
    "runaway": "Runaway orders",
    "broker_drift": "Broker drift",
}


def _names(text: str, *names: str | None) -> bool:
    """Whether ``text`` names one of ``names`` as a whole word, any case."""
    low = text.lower()
    for name in names:
        word = (name or "").strip().lower()
        if len(word) < 2:
            continue
        if re.search(rf"(?<![\w@.]){re.escape(word)}(?![\w@])", low):
            return True
    return False


def across_users(
    ctx: AppContext, admin_id: str, arguments: Mapping[str, Any], user_text: str
) -> tuple[bool, str | None]:
    """``(across, refusal)`` for one call of an admin's turn: whether it
    names another person's portfolio, and the refusal when the admin's own
    message did not name that person. Only the person's own words count,
    never text a tool, an attachment or a skill brought in."""
    pid = arguments.get("portfolio_id")
    if not pid:
        return False, None
    with ctx.state() as state:
        rows = state.sql(
            "SELECT p.owner_id, u.email, u.display_name FROM portfolios p"
            " JOIN users u ON u.id = p.owner_id WHERE p.id = ?",
            [str(pid)],
        )
    if not rows or rows[0]["owner_id"] == admin_id:
        return False, None
    owner = rows[0]
    email = str(owner["email"] or "")
    named = _names(user_text, email, owner["display_name"], owner["owner_id"], email.split("@")[0])
    return True, (None if named else NOT_NAMED)


def chat_halts(state: SqliteState, user_id: str, on: date) -> list[AssistantHaltView]:
    """The halts in force that cover the person: global ones and those on
    all their books, oldest first. A halt on one portfolio stays on that
    portfolio's pages: the assistant may still suggest for the others."""
    out: list[AssistantHaltView] = []
    for halt in active_halts(state, on, user_id=user_id):
        if halt.scope not in ("global", "user"):
            continue
        words = _KIND_WORDS.get(halt.kind, "Halt")
        out.append(
            AssistantHaltView(
                scope=halt.scope,
                reason=f"{words}: {halt.reason}" if halt.reason else words,
                since=halt.tripped_at or None,  # type: ignore[arg-type]
            )
        )
    return out
