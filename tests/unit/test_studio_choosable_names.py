"""The names a strategy could choose on a day, with the lake read once
(REQ-FLOW-LIVE-7, REQ-FLOW-LIVE-9)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pandas as pd
import pytest

from stonks.app.studio_values import ChoosableNames, known_names
from stonks.core.interval import Interval
from stonks.production.universe import EmptyUniverseError, production_tickers
from tests.unit.test_studio_values_known_names import _daily, _instrument

DAILY_RUN = {"kind": "names.daily_run", "set": {"asset_classes": ["equity"]}}


def _document(names: dict[str, Any] | None = DAILY_RUN) -> dict[str, Any]:
    blocks = [] if names is None else [{"id": "names", **names}]
    return {"decides": {"interval": "1d"}, "blocks": blocks}


@pytest.fixture
def filled(lake):
    for ticker in ("A.US", "B.US", "C.US", "D.US"):
        _instrument(lake, ticker)
    _instrument(lake, "BTC-USD.CC", "crypto")
    lake.upsert_prices(_daily("A.US", date(2024, 1, 2), 300))
    lake.upsert_prices(_daily("B.US", date(2024, 1, 2), 30))
    lake.upsert_prices(_daily("C.US", date(2024, 9, 1), 30))
    lake.upsert_prices(_daily("BTC-USD.CC", date(2024, 1, 2), 30))
    lake.upsert_universe_membership(
        pd.DataFrame(
            {
                "universe_id": "mine",
                "ticker": ["A.US", "B.US", "B.US", "C.US", "BTC-USD.CC"],
                "start_date": [
                    date(2024, 2, 1),
                    date(2024, 2, 1),
                    date(2024, 6, 1),
                    date(2024, 5, 1),
                    date(2024, 2, 1),
                ],
                "end_date": [None, date(2024, 4, 1), None, date(2024, 7, 1), None],
                "source": "test",
            }
        )
    )
    return lake


class _Counting:
    """Hands the lake over and counts how often it was needed."""

    def __init__(self, lake: Any) -> None:
        self.lake, self.times = lake, 0

    def __call__(self) -> Any:
        self.times += 1
        return self.lake


def _slow(lake: Any, universe: Any, day: date) -> list[str]:
    """What the daily run resolves for the day, one read of the lake a day."""
    try:
        names = production_tickers(lake, universe, day)
    except (EmptyUniverseError, KeyError):
        return known_names(lake, ["equity"], day, Interval.DAY_1)
    known = lake.get_asset_classes(names)
    return [t for t in names if (known.get(t) or "equity") == "equity"]


@pytest.mark.parametrize("universe", ["mine", "nobody", [], ["C.US", "A.US", "A.US", "BTC-USD.CC"]])
def test_every_day_has_the_names_of_the_daily_run_from_one_read(filled, universe):
    names = ChoosableNames(_document(), universe)
    lake = _Counting(filled)
    days = [date(2024, 1, 1) + timedelta(days=k) for k in range(0, 330, 7)]
    days += [date(2024, 2, 1), date(2024, 4, 1), date(2024, 6, 1), date(2024, 7, 1)]
    seen = [names.on(day, lake) for day in days]
    assert seen == [_slow(filled, universe, day) for day in days]
    assert (len({tuple(s) for s in seen}) > 1) is (
        universe != ["C.US", "A.US", "A.US", "BTC-USD.CC"]
    )
    needed = lake.times
    assert [names.on(day, lake) for day in days] == seen
    assert lake.times == needed, "a day seen before or not, nothing is read again"


def test_a_typed_list_needs_no_lake(filled):
    typed = {"kind": "names.typed", "set": {"tickers": ["B.US", "A.US"]}}
    lake = _Counting(filled)
    assert ChoosableNames(_document(typed), "mine").on(date(2024, 3, 1), lake) == ["B.US", "A.US"]
    assert ChoosableNames(_document(None), "mine").on(date(2024, 3, 1), lake) == []
    assert lake.times == 0
