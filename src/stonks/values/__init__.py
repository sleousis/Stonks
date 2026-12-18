"""The preview worker that works out block values (FLOW12, REQ-FLOW-LIVE-6, -7, -10).

One warm process beside the app, with a fixed memory cap and no lake of its
own: the app reads the bars and hands them over. The queue is shared fairly
between people, a newer edit replaces the older preview, a hard limit ends
every preview, and the worker pauses while a trading run works or free
memory is low.
"""

from stonks.values.settings import StudioSettings, CostLimits, ValuesSettings
from stonks.values.worker import Ticket, ValuesWorker

__all__ = [
    "StudioSettings",
    "CostLimits",
    "Ticket",
    "ValuesSettings",
    "ValuesWorker",
]
