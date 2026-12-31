"""Which names a strategy that ranks sees (REQ-PORT-TICK-25).

A strategy with an empty ``universe`` param ranks what its view of the lake
lists. Every place that scores strategies has to say what that is, or it ranks
and reads the whole lake (P49)."""

from __future__ import annotations

import ast
from pathlib import Path

import pandas as pd
import pytest

import stonks
from stonks.config import Settings
from stonks.core.interval import Interval
from stonks.engine.sessions import NO_HALTS
from stonks.engine.step import DecisionStep, StepBook
from stonks.lab.dataset import LabDataset, data_tickers, listed_tickers
from stonks.production.settings_builder import build_tick_settings
from stonks.production.tick import _pit_session
from stonks.store.lake import DuckDBLake
from stonks.store.pit import WHOLE_LAKE, PitSession, PointInTimeLake
from stonks.strategies._common import strategy_view
from stonks.strategies.examples.buy_and_hold import BuyAndHold

SRC = Path(stonks.__file__).parent
DAYS = pd.bdate_range("2026-01-05", periods=5)
DAY = DAYS[-1].date()
DAILY = Interval.DAY_1

#: Reads its view's cutoffs and scores nothing.
SAYS_NOTHING = {("lab/survival/lookahead.py", "_cut")}


class Reads(BuyAndHold):
    """Reads one ticker it does not trade."""

    def data_tickers(self) -> tuple[str, ...]:
        return ("REF.US",)


@pytest.fixture(scope="module")
def lake():
    lake = DuckDBLake(Path(":memory:"))
    lake.migrate()
    for ticker in ("A.US", "B.US", "C.US", "REF.US", "SPY.US"):
        price = {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "adj_close": 1.0}
        frame = pd.DataFrame({"ticker": ticker, "timestamp": DAYS, **price, "volume": 1.0})
        lake.upsert_bars(frame, DAILY)
    yield lake
    lake.close()


def _sessions_without_a_choice() -> set[tuple[str, str]]:
    """``(file, function)`` of every ``PitSession(...)`` in ``src/`` that does
    not pass ``listed``."""
    found = set()
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "PitSession(" not in text:
            continue
        scopes: list[tuple[str, ast.AST]] = [("", ast.parse(text))]
        while scopes:
            scope, node = scopes.pop()
            if isinstance(node, ast.FunctionDef):
                scope = node.name
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "PitSession"
                and not any(k.arg == "listed" for k in node.keywords)
            ):
                found.add((path.relative_to(SRC).as_posix(), scope))
            scopes.extend((scope, child) for child in ast.iter_child_nodes(node))
    return found


def test_every_session_says_which_names_it_lists():
    """Pass ``listed=listed_tickers(...)``, or ``listed=WHOLE_LAKE`` where
    nothing is ranked."""
    assert _sessions_without_a_choice() == SAYS_NOTHING


def test_a_view_lists_what_it_is_given_and_the_session_otherwise(lake):
    session = PitSession(lake, listed=["A.US", "B.US", "GONE.US"])
    assert session.at(DAY).bar_tickers(DAILY) == ["A.US", "B.US"]
    wider = session.at(DAY, listed=["A.US", "REF.US", "A.US"])
    assert wider.listed == ("A.US", "REF.US")
    assert wider.bar_tickers(DAILY) == ["A.US", "REF.US"]
    assert session.at(DAY).listed == ("A.US", "B.US", "GONE.US")
    everything = PitSession(lake, listed=WHOLE_LAKE).at(DAY)
    assert everything.listed is None and len(everything.bar_tickers(DAILY)) == 5
    assert PointInTimeLake(lake, DAY, listed=["B.US"]).bar_tickers(DAILY) == ["B.US"]


def test_a_strategys_view_adds_the_tickers_it_declares(lake):
    session = PitSession(lake, listed=["A.US"])
    plain = strategy_view(session, BuyAndHold({"ticker": "A.US"}), DAY, decision_interval=DAILY)
    reads = strategy_view(session, Reads({"ticker": "A.US"}), DAY, decision_interval=DAILY)
    assert plain.bar_tickers(DAILY) == ["A.US"]
    assert reads.bar_tickers(DAILY) == ["A.US", "REF.US"]
    assert reads.pit_session is plain.pit_session is session  # one bar cache
    whole = strategy_view(PitSession(lake), Reads({"ticker": "A.US"}), DAY, decision_interval=DAILY)
    assert whole.listed is None


@pytest.mark.parametrize("benchmark", ["auto", "EW", "none", "C.US"])
def test_a_run_lists_what_a_lab_dataset_lists(lake, benchmark):
    strategy = Reads({"ticker": "A.US"})
    dataset = LabDataset(lake=lake, universe=["A.US", "B.US"], benchmark=benchmark)
    in_the_lab = data_tickers(dataset.for_strategy(strategy))
    assert listed_tickers(["A.US", "B.US"], benchmark, strategy) == tuple(in_the_lab)


def test_the_daily_run_lists_its_universe_and_the_labs_benchmark(lake):
    settings = Settings.model_validate({"lab": {"benchmark": "C.US"}})
    assert _pit_session(build_tick_settings(settings, ["A.US"]), lake, DAY).listed == (
        "A.US",
        "C.US",
    )


def test_a_run_over_a_few_tickers_ranks_them_in_the_configured_universe(lake):
    config = Settings.model_validate(
        {"production": {"universe": ["A.US", "B.US"]}, "lab": {"benchmark": "none"}}
    )
    scoped = build_tick_settings(config, ["B.US", "C.US"], scoped=True)
    assert scoped.universe == ["B.US", "C.US"]
    assert set(_pit_session(scoped, lake, DAY).listed) == {"A.US", "B.US", "C.US"}
    # a stored universe with no members yet leaves the run its own tickers
    stored = Settings.model_validate(
        {"production": {"universe": "nobody"}, "lab": {"benchmark": "none"}}
    )
    scoped = build_tick_settings(stored, ["B.US"], scoped=True)
    assert _pit_session(scoped, lake, DAY).listed == ("B.US",)


def test_the_engine_step_lists_its_universe_unless_told_more(lake):
    def step(**kw):
        return DecisionStep(
            {"s": BuyAndHold({"ticker": "A.US"})},
            [StepBook(id="b")],
            lake,
            universe=["A.US", "B.US"],
            portfolio=lambda _book: None,
            halts=NO_HALTS,
            **kw,
        )

    assert step()._pit.listed == ("A.US", "B.US")
    assert step(listed=["A.US", "B.US", "SPY.US"])._pit.listed == ("A.US", "B.US", "SPY.US")
