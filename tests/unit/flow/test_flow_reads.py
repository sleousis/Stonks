"""A block that reads data it does not declare fails here (REQ-FLOW-DOC-6).

Each block runs inside a real strategy on a lake that writes down every
read. What was read must be in what the strategy says it needs."""

from __future__ import annotations

import copy
from datetime import date, datetime
from typing import Any

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.core.types import Portfolio
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession
from stonks.strategies.flow import check
from stonks.strategies.flow.measure import Measure
from stonks.strategies.flow.needs import needs_of
from stonks.strategies.flow.registry import block_registry
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules.sample import synthetic_bars
from tests.unit.flow.kit import block, dip
from tests.unit.flow.test_flow_sizing import pair, sized

NAMES = ("ONE.US", "TWO.US")
#: The table each read of the lake opens. ``None``: what an instrument is
#: called or which class it is in, which every strategy may ask.
TABLE: dict[str, str | None] = {
    "get_bars": "bars",
    "get_bars_many": "bars",
    "bar_tickers": "bars",
    "get_corporate_actions": "splits",
    "get_stock_splits": "splits",
    "get_dividends": "dividends",
    "get_macro_series": "macro",
    "get_macro_series_versions": "macro",
    "get_macro_series_as_of": "macro",
    "members_as_of": "membership",
    "members_between": "membership",
    "get_universe_membership": "membership",
    "get_income_statements": "statements",
    "get_balance_sheets": "statements",
    "get_cash_flow_statements": "statements",
    "get_cash_flows": "statements",
    "get_statement_versions": "statements",
    "get_statement_history": "statements",
    "get_filed_facts": "statements",
    "get_asset_classes": None,
}


class RecordingLake(DuckDBLake):
    """Writes down each read, by the name of the method."""

    def __getattribute__(self, name: str) -> Any:
        if name.startswith(("get_", "members_", "bar_tickers")):
            object.__getattribute__(self, "seen").add(name)
        return super().__getattribute__(name)


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    path = tmp_path_factory.mktemp("reads") / "lake.duckdb"
    RecordingLake.seen = set()  # type: ignore[attr-defined]
    with RecordingLake(path) as made:
        made.migrate()
        for seed, ticker in enumerate((*NAMES, "SPY.US")):
            bars = synthetic_bars(700, seed=seed, start="2023-01-02")
            made.upsert_prices(
                bars.assign(
                    ticker=ticker,
                    date=pd.to_datetime(bars["timestamp"]).dt.date,
                    adj_close=bars["close"],
                )[["ticker", "date", "open", "high", "low", "close", "adj_close", "volume"]]
            )
        made.upsert_universe_membership(
            pd.DataFrame(
                [
                    {"universe_id": "LIST", "ticker": t, "start_date": SINCE, "end_date": None}
                    for t in NAMES
                ]
            )
        )
        yield made


def _with(kind: str) -> dict[str, Any]:
    """A strategy that uses a block of ``kind``."""
    if kind == "decide.pairs":
        return pair(list(NAMES))
    if kind.startswith("size."):
        return sized(kind)
    doc = copy.deepcopy(dip())
    found = block_registry()[kind]
    if isinstance(found, Measure):
        doc["blocks"][1] = {
            "id": "rsi",
            "kind": kind,
            "set": dict(found.start),
            "in": {"prices": "names"},
        }
    elif kind == "measure.score":
        doc["blocks"].insert(2, {"id": "score", "kind": kind, "in": {"number": "rsi"}})
        block(doc, "hold")["in"]["rank"] = "score"
    elif kind == "names.stored":
        doc["blocks"][0] = {"id": "names", "kind": kind, "set": {"universe": "LIST"}}
    elif kind == "names.typed":
        doc["blocks"][0] = {"id": "names", "kind": kind, "set": {"tickers": list(NAMES)}}
    elif kind == "decide.market":
        doc["blocks"].insert(1, {"id": "m", "kind": kind, "set": {"vix_at_most": 25}})
        block(doc, "hold")["in"]["market"] = "m"
    elif kind == "decide.share":
        doc["blocks"].insert(1, {"id": "s", "kind": kind, "in": {"says": "buy"}})
        doc["blocks"].insert(2, {"id": "m", "kind": "decide.market", "in": {"also": "s"}})
        block(doc, "hold")["in"]["market"] = "m"
    elif kind == "decide.schedule":
        doc["blocks"].insert(1, {"id": "d", "kind": kind})
        block(doc, "hold")["in"]["days"] = "d"
    return doc


SINCE = date(2000, 1, 1)


def _run(lake: RecordingLake, doc: dict[str, Any]) -> tuple[set[str], set[str]]:
    """``(tables read, tables declared)`` over one decision."""
    result = check(doc)
    needs = needs_of(result)
    assert result.rules is not None and needs is not None, result.problems
    strategy = RuleStrategy({"spec": result.rules.model_dump(mode="json")})
    lake.seen.clear()  # type: ignore[attr-defined]
    at = datetime(2025, 8, 29)
    view = PitSession(lake, listed=NAMES, traded=NAMES).at(at, decision_interval=Interval.DAY_1)
    lake.seen.clear()  # type: ignore[attr-defined]
    picks = [(strategy.estimate_return(t, at, view), t) for t in NAMES]
    strategy.decide(
        [(s, t) for s, t in picks if s is not None],
        Portfolio(cash=1000.0, positions={}, entries={}),
        dict.fromkeys(NAMES, 50.0),
        at,
    )
    seen: set[str] = lake.seen  # type: ignore[attr-defined]
    unknown = {m for m in seen if m not in TABLE}
    assert not unknown, f"say which table these read: {unknown}"
    return {t for m in seen if (t := TABLE[m]) is not None}, set(needs.tables)


@pytest.mark.parametrize("kind", sorted(block_registry()))
def test_every_table_a_block_reads_is_declared(lake: RecordingLake, kind: str) -> None:
    doc = _with(kind)
    assert any(b["kind"] == kind for b in doc["blocks"])
    read, declared = _run(lake, doc)
    assert "bars" in read
    assert read <= declared, f"{kind} reads {read - declared} and declares it nowhere"


def test_an_undeclared_read_is_caught(lake, monkeypatch) -> None:
    monkeypatch.setattr(type(block_registry()["names.stored"]), "reads", ())
    read, declared = _run(lake, _with("names.stored"))
    assert "membership" in read - declared


def test_the_list_is_the_one_of_the_day(lake: RecordingLake) -> None:
    assert sorted(lake.members_as_of("LIST", date(2025, 8, 29))) == sorted(NAMES)
