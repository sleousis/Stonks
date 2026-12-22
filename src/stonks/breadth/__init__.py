"""Market breadth (roadmap 23.14): how many stocks take part in a move.

Display only. Nothing here trades or feeds a rule. The service reads daily
bars from the lake and :func:`market_breadth` turns them into counts and
plain words.
"""

from typing import TYPE_CHECKING

from stonks.breadth.settings import BreadthSettings
from stonks.core.lazy import lazy_exports

if TYPE_CHECKING:  # pragma: no cover
    from stonks.breadth.compute import AboveAverage, Breadth, BreadthLine, market_breadth

# The compute module needs pandas; settings do not (performance plan row 4).
__getattr__ = lazy_exports(
    __name__,
    dict.fromkeys(
        ("AboveAverage", "Breadth", "BreadthLine", "market_breadth"), "stonks.breadth.compute"
    ),
)

__all__ = ["AboveAverage", "Breadth", "BreadthLine", "BreadthSettings", "market_breadth"]
