"""What Today says about a person's markets (REQ-UX-TODAY-12 to 15).

Display only. Nothing here trades, sizes or feeds a rule. The service
(:mod:`stonks.app.today_markets`) reads stored bars, calendars and news, and
the modules here turn them into plain facts:

- :mod:`~stonks.today.moves`: what moved, how unusual that is, and the dated
  facts between the two closes. They are never called the cause.
- :mod:`~stonks.today.exchanges`: whether an exchange is open and when that
  changes, with early closes and holidays.
- :mod:`~stonks.today.indices`: which index charts a person sees.
- :mod:`~stonks.today.headlines`: one line per story, as plain text.
"""

from stonks.today.settings import IndexSpec, TodaySettings

__all__ = ["IndexSpec", "TodaySettings"]
