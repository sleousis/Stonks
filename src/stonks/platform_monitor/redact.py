"""Scrub log text before any view shows it. The patterns are shared with the
app's log pipeline in :mod:`stonks.core.redact`."""

from __future__ import annotations

from stonks.core.redact import REDACTED, redact

__all__ = ["REDACTED", "redact"]
