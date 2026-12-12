"""The ``mode`` and ``live`` fields of every order, ticket, preview and
portfolio view (REQ-API-WRITE-5), so no client infers paper vs live.

The answer comes from :mod:`stonks.production.live.stamp`, the one helper
the notifications, Telegram and MCP read too.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from stonks.production.live.stamp import ModeName

MODE_DESCRIPTION = (
    "How the book acts on signals: notify, paper, approve or auto. For a strategy's order, "
    "the mode of that follow; otherwise the strongest of the book's follows."
)
LIVE_DESCRIPTION = "The book trades real money (LIVE). False: paper money (PAPER)."


class BookStamped(BaseModel):
    """A view about one book: its mode and its PAPER or LIVE answer."""

    mode: ModeName = Field(description=MODE_DESCRIPTION)
    live: bool = Field(description=LIVE_DESCRIPTION)
