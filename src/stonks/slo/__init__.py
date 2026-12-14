"""Service levels (SLOs): the written targets, what was measured against them
and how much of the quarter's error budget is left (docs/slo.md).

- :mod:`stonks.slo.settings` holds the targets.
- :mod:`stonks.slo.levels` holds one module per service level.
- :mod:`stonks.slo.probe` asks the API every minute of market hours.
- :mod:`stonks.slo.service` builds the board the console shows.
- :mod:`stonks.slo.job` warns on a spent budget and reports weekly.
"""
