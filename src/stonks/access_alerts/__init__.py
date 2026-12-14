"""Spikes in sign-ups, failed sign-ins and rate-limited requests, told to
every admin within five minutes (REQ-QUAL-OBS-7, docs/security.md).

``stonks.config`` imports this package for its settings, so the watch, which
needs the notify package, is imported from its own module."""

from stonks.access_alerts.settings import AccessAlertsSettings

__all__ = ["AccessAlertsSettings"]
