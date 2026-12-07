"""The AG-UI encoder as the API serves it.

The mapping lives in :mod:`stonks.assistant.agui` (the turn runner's event
log stores wire events, so the service layer needs it without importing
the API package); this module re-exports it for the routes.
"""

from __future__ import annotations

from stonks.assistant.agui import Wire, heartbeat_frame, sse_frame, to_agui

__all__ = ["Wire", "heartbeat_frame", "sse_frame", "to_agui"]
