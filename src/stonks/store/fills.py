"""Fills as they were made.

An order partly filled before a split and still working on its ex-date is
counted in new shares from then on, by the broker and in ``orders`` alike,
so its booked fills are moved with it. ``fills.split_factor`` holds that
ratio. Whoever compares a fill with its order reads ``quantity``. Whoever
carries fills through splits, or shows the day's trades, starts from
:data:`AS_TRADED`, or the split would count twice.
"""

from __future__ import annotations

#: The quantity and price of ``fills f`` in the shares of the day it was made.
AS_TRADED = "f.quantity / f.split_factor AS quantity, f.price * f.split_factor AS price"
