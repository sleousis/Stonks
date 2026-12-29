"""BL-49: the ranker scores through a point-in-time lake, and drops names
that are not members of the tick's stored universe on the tick date."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import pandas as pd

from stonks.config import Settings
from stonks.core.interval import Interval
from stonks.production.ranker import Ranker
from stonks.production.settings_builder import build_tick_settings
from stonks.store.pit import PointInTimeLake

AS_OF = date(2026, 3, 2)


class _Recorder:
    applicable_asset_classes = ("equity",)

    def __init__(self) -> None:
        self.seen: list[tuple[str, Any]] = []

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        self.seen.append((ticker, lake))
        return 1.0


@dataclass
class _Handle:
    id: str
    class_path: str = "x:y"


class _Registry:
    def __init__(self, strategies: dict[str, Any]) -> None:
        self._strategies = strategies

    def list_all(self, status: str | None = None) -> list[_Handle]:
        return [_Handle(sid) for sid in self._strategies]

    def load(self, sid: str) -> Any:
        return self._strategies[sid]


class _Lake:
    def __init__(self, members: dict[str, list[str]] | None = None) -> None:
        self.members = members or {}
        self.asked: list[tuple[str, Any, Any]] = []

    def get_asset_classes(self, tickers: list[str]) -> dict[str, str]:
        return dict.fromkeys(tickers, "equity")

    def sql(self, query: str, params: Any = None) -> pd.DataFrame:
        return pd.DataFrame({"names": [0], "last": [None]})  # no bars

    def members_between(self, universe_id: str, start: Any, end: Any) -> list[str]:
        self.asked.append((universe_id, start, end))
        return self.members.get(universe_id, [])


def _ranker(lake: _Lake, strategy: _Recorder, **kw: Any) -> Ranker:
    return Ranker(
        registry=_Registry({"s": strategy}),  # type: ignore[arg-type]
        lake=lake,  # type: ignore[arg-type]
        universe=["A.US", "B.US", "C.US"],
        **kw,
    )


def test_strategies_get_a_point_in_time_view_of_the_tick_date():
    strategy = _Recorder()
    signals = _ranker(_Lake(), strategy).score(AS_OF)
    lakes = {id(lake) for _, lake in strategy.seen}
    assert len(lakes) == 1
    view = strategy.seen[0][1]
    assert isinstance(view, PointInTimeLake)
    assert view.as_of == datetime(2026, 3, 2)
    assert view.decision_interval == Interval.DAY_1
    # the view lives as long as the signals (wrappers recall it in decide)
    assert signals.lake_view is view and signals.views == {"s": view}
    # and a strategy that ranks sees the run's names, not the whole lake
    assert view.listed == ("A.US", "B.US", "C.US")


def test_a_stored_universe_drops_names_that_are_not_members_on_the_tick_date():
    lake = _Lake({"idx": ["A.US", "C.US"]})
    strategy = _Recorder()
    signals = _ranker(lake, strategy, universe_id="idx").score(AS_OF)
    assert sorted(signals.scores["s"]) == ["A.US", "C.US"]
    assert {t for t, _ in strategy.seen} == {"A.US", "C.US"}
    assert lake.asked == [("idx", AS_OF, AS_OF)]
    assert signals.universe == ("A.US", "C.US")


def test_without_a_universe_id_every_name_is_scored():
    strategy = _Recorder()
    signals = _ranker(_Lake(), strategy).score(AS_OF)
    assert sorted(signals.scores["s"]) == ["A.US", "B.US", "C.US"]


def test_the_tick_settings_carry_the_universe_id_only_for_the_full_tick():
    settings = Settings.model_validate({"production": {"universe": "sp500"}})
    assert build_tick_settings(settings, ["A.US"]).universe_id == "sp500"
    # explicit tickers (a scoped tick) are traded as given
    assert build_tick_settings(settings, ["A.US"], scoped=True).universe_id is None
    listed = Settings.model_validate({"production": {"universe": ["A.US"]}})
    assert build_tick_settings(listed, ["A.US"]).universe_id is None


def test_rankers_of_one_tick_share_the_session_they_are_given():
    """The tick hands one PitSession to its active, trial and model-book
    rankers, so their strategies share one bar cache (performance plan row 1)."""
    from stonks.store.pit import PitSession

    session = PitSession(_Lake())
    first, second = _Recorder(), _Recorder()
    _ranker(session.lake, first, session=session).score(AS_OF)
    _ranker(session.lake, second, session=session).score(AS_OF)
    assert first.seen[0][1].pit_session is session
    assert second.seen[0][1].pit_session is session


def test_each_strategy_sees_the_tickers_it_declares_and_no_other_ones():
    class Reads(_Recorder):
        def data_tickers(self) -> tuple[str, ...]:
            return ("REF.US",)

    reads, plain = Reads(), _Recorder()
    signals = Ranker(
        registry=_Registry({"reads": reads, "plain": plain}),  # type: ignore[arg-type]
        lake=_Lake(),  # type: ignore[arg-type]
        universe=["A.US"],
    ).score(AS_OF)
    assert signals.views["reads"].listed == ("A.US", "REF.US")
    assert signals.views["plain"].listed == ("A.US",)
    assert signals.views["plain"] is signals.lake_view
    # still one session, so one bar cache
    assert signals.views["reads"].pit_session is signals.lake_view.pit_session
    merged = _ranker(_Lake(), _Recorder()).score(AS_OF).merged(signals)
    assert set(merged.views) == {"s", "reads", "plain"}


def test_a_strategy_that_cannot_say_what_it_reads_is_not_scored():
    class Broken(_Recorder):
        def data_tickers(self) -> tuple[str, ...]:
            raise RuntimeError("no params")

    signals = _ranker(_Lake(), Broken()).score(AS_OF)
    assert signals.scores == {} and signals.unscored["s"].whole


def test_twenty_strategies_read_each_ticker_once(tmp_path):
    """Every Momentum instance keeps its own LakeBarCaches, but the bars
    come from the session: one bar read and one corporate-action read per
    ticker per tick, however many strategies score it."""
    import numpy as np
    import pandas as pd

    from stonks.store.lake import DuckDBLake
    from stonks.strategies.examples.momentum import Momentum

    names = ["A.US", "B.US", "C.US"]
    days = pd.bdate_range(end="2026-02-27", periods=120)
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    rng = np.random.default_rng(3)
    frames = []
    for name in names:
        close = 50.0 * np.exp(np.cumsum(rng.normal(0.001, 0.01, len(days))))
        frames.append(
            pd.DataFrame(
                {
                    "ticker": name,
                    "date": [d.date() for d in days],
                    "open": close,
                    "high": close,
                    "low": close,
                    "close": close,
                    "adj_close": close,
                    "volume": 1_000,
                }
            )
        )
    lake.upsert_prices(pd.concat(frames, ignore_index=True))
    lake.con.executemany(
        "INSERT INTO instruments (id, asset_class) VALUES (?, 'equity')", [[n] for n in names]
    )
    counts = {"bars": 0, "actions": 0}
    get_bars, get_actions = lake.get_bars, lake.get_corporate_actions

    def counting_bars(*a: Any, **k: Any) -> Any:
        counts["bars"] += 1
        return get_bars(*a, **k)

    def counting_actions(*a: Any, **k: Any) -> Any:
        counts["actions"] += 1
        return get_actions(*a, **k)

    lake.get_bars = counting_bars  # type: ignore[method-assign]
    lake.get_corporate_actions = counting_actions  # type: ignore[method-assign]
    strategies = {
        f"mom_{i}": Momentum({"lookback_days": 20 + i, "skip_days": 2, "threshold": -1.0})
        for i in range(20)
    }
    try:
        signals = Ranker(
            registry=_Registry(strategies),  # type: ignore[arg-type]
            lake=lake,
            universe=names,
            threshold=-1.0,
        ).score(AS_OF)
    finally:
        lake.close()
    assert counts == {"bars": len(names), "actions": len(names)}
    # every strategy still scores with its own lookback
    assert len({tuple(sorted(s.items())) for s in signals.scores.values()}) == 20
