"""Shared documents and rule specs for the flow tests."""

from __future__ import annotations

import copy
from typing import Any

from hypothesis import strategies as st

from stonks.strategies.flow import FlowDocument, FlowState, apply_edits
from stonks.strategies.flow.edits import parse_edits
from stonks.strategies.rules.spec import FUNDAMENTAL_KINDS, PriceField, RuleSpec, validate_spec

TODAY = "2026-12-14"

#: The strategy of docs/design/visual-studio.md, section 6.
DIP: dict[str, Any] = {
    "format": "stonks.flow",
    "version": 1,
    "name": "Buy the dip in strong stocks",
    "hypothesis": "Frightened sellers push good companies too low for a few days.",
    "decides": {"interval": "1d"},
    "blocks": [
        {"id": "names", "kind": "names.daily_run", "v": 1, "set": {"asset_classes": ["equity"]}},
        {
            "id": "rsi",
            "kind": "measure.rsi",
            "v": 1,
            "set": {"period": 14},
            "in": {"prices": "names"},
        },
        {
            "id": "avg",
            "kind": "measure.sma",
            "v": 1,
            "set": {"period": 50},
            "in": {"prices": "names"},
        },
        {"id": "close", "kind": "measure.close", "v": 1, "in": {"prices": "names"}},
        {
            "id": "buy",
            "kind": "decide.when",
            "v": 1,
            "in": {"a": "rsi", "b": "close", "c": "avg"},
            "set": {"all": [["a", "<", 30], ["b", ">", "c"]]},
        },
        {
            "id": "sell",
            "kind": "decide.when",
            "v": 1,
            "in": {"a": "rsi"},
            "set": {"all": [["a", ">", 55]]},
        },
        {
            "id": "hold",
            "kind": "decide.hold",
            "v": 1,
            "in": {"names": "names", "buy": "buy", "sell": "sell", "rank": "rsi"},
            "set": {"prefer": "low", "most": 5, "stop_loss": 0.08},
        },
        {"id": "size", "kind": "size.equal", "v": 1, "in": {"picks": "hold"}},
        {"id": "out", "kind": "targets", "v": 1, "in": {"weights": "size"}},
    ],
}


#: A dip buyer as version 1 rules, fixed here so a template change leaves these tests alone.
DIP_RULES: dict[str, Any] = {
    "version": 1,
    "name": "RSI mean reversion",
    "interval": "1d",
    "universe": {"asset_classes": ["equity"]},
    "indicators": [
        {"id": "rsi14", "kind": "rsi", "period": 14},
        {"id": "sma50", "kind": "sma", "period": 50},
        {"id": "close", "kind": "close"},
    ],
    "entry": {
        "type": "all",
        "conditions": [
            {
                "type": "compare",
                "left": {"type": "indicator", "id": "rsi14"},
                "op": "<",
                "right": {"type": "constant", "value": 30},
            },
            {
                "type": "compare",
                "left": {"type": "indicator", "id": "close"},
                "op": ">",
                "right": {"type": "indicator", "id": "sma50"},
            },
        ],
    },
    "exit": {
        "type": "compare",
        "left": {"type": "indicator", "id": "rsi14"},
        "op": ">",
        "right": {"type": "constant", "value": 55},
    },
    "exit_when_entry_false": False,
    "rank": {"by": "rsi14", "order": "asc"},
    "sizing": {"max_positions": 5, "allocation": 1.0},
    "risk": {"stop_loss_pct": 0.08, "take_profit_pct": None},
}


def dip() -> dict[str, Any]:
    return copy.deepcopy(DIP)


def block(doc: dict[str, Any], block_id: str) -> dict[str, Any]:
    return next(b for b in doc["blocks"] if b["id"] == block_id)


def state(doc: dict[str, Any] | None = None) -> FlowState:
    return FlowState(FlowDocument.model_validate(doc if doc is not None else dip()))


def edit(start: FlowState, *edits: dict[str, Any], today: str = TODAY):
    return apply_edits(start, parse_edits(edits), today=today)


# ---- random version 1 specs ----------------------------------------------------

_IDS = [f"m{i}" for i in range(6)]
_LENGTH = st.integers(1, 1000)
_SOURCE = st.sampled_from(PriceField.__args__)


def _indicator(ind_id: str) -> st.SearchStrategy[dict[str, Any]]:
    def of(kind: str, **parts: Any) -> st.SearchStrategy[dict[str, Any]]:
        return st.fixed_dictionaries({"id": st.just(ind_id), "kind": st.just(kind), **parts})

    plain = ("close", "volume", *FUNDAMENTAL_KINDS)
    lengths = ("roc", "trailing_return", "atr", "donchian_high", "donchian_low", "efficiency_ratio")
    return st.one_of(
        st.sampled_from(plain).flatmap(of),
        st.sampled_from(lengths).flatmap(lambda k: of(k, period=_LENGTH)),
        st.sampled_from(("sma", "ema")).flatmap(lambda k: of(k, period=_LENGTH, source=_SOURCE)),
        of("rsi", period=st.integers(2, 1000)),
        of("zscore", period=st.integers(2, 1000), source=_SOURCE),
        of("kama", period=_LENGTH, fast=st.integers(1, 9), slow=st.integers(10, 99)),
    )


def _conditions(ids: list[str]) -> st.SearchStrategy[dict[str, Any]]:
    measure = st.sampled_from(ids).map(lambda i: {"type": "indicator", "id": i})
    number = st.floats(-1e6, 1e6).map(lambda v: {"type": "constant", "value": v})
    op = st.sampled_from(["<", "<=", ">", ">=", "crosses_above", "crosses_below"])
    sides = st.one_of(
        st.tuples(measure, number), st.tuples(number, measure), st.tuples(measure, measure)
    )
    compare = st.tuples(sides, op).map(
        lambda x: {"type": "compare", "left": x[0][0], "op": x[1], "right": x[0][1]}
    )

    def wider(inner: st.SearchStrategy[dict[str, Any]]) -> st.SearchStrategy[dict[str, Any]]:
        group = st.lists(inner, min_size=1, max_size=4)
        return st.one_of(
            group.map(lambda c: {"type": "all", "conditions": c}),
            group.map(lambda c: {"type": "any", "conditions": c}),
            inner.map(lambda c: {"type": "not", "condition": c}),
        )

    return st.recursive(compare, wider, max_leaves=8)


@st.composite
def rule_specs(draw: st.DrawFn) -> RuleSpec:
    """Any version 1 rule spec a person could have."""
    ids = _IDS[: draw(st.integers(1, len(_IDS)))]
    maybe = st.none
    return validate_spec(
        {
            "version": 1,
            "name": draw(st.text(max_size=20)),
            "description": draw(st.text(max_size=20)),
            "hypothesis": draw(st.text(max_size=20)),
            "interval": draw(st.sampled_from(["1d", "1h", "4h", "1w", "15m"])),
            "universe": {
                "asset_classes": draw(
                    st.lists(st.sampled_from(["crypto", "bond", "commodity"]), unique=True)
                )
                + ["equity"],
                "tickers": draw(
                    maybe() | st.lists(st.sampled_from(["AAPL.US", "MSFT.US", "A.US"]), min_size=1)
                ),
            },
            "indicators": [draw(_indicator(i)) for i in ids],
            "entry": draw(_conditions(ids)),
            "exit": draw(maybe() | _conditions(ids)),
            "exit_when_entry_false": draw(st.booleans()),
            "rank": {
                "by": draw(st.sampled_from(ids)),
                "order": draw(st.sampled_from(["asc", "desc"])),
            },
            "sizing": {
                "max_positions": draw(st.integers(1, 100)),
                "top_k": draw(maybe() | st.integers(1, 100)),
                "allocation": draw(st.floats(0.01, 1.0)),
            },
            "risk": {
                "stop_loss_pct": draw(maybe() | st.floats(0.01, 0.99)),
                "take_profit_pct": draw(maybe() | st.floats(0.01, 100.0)),
                "trailing_stop_vol_multiple": draw(maybe() | st.floats(0.25, 3.0)),
                "trailing_stop_atr_multiple": draw(maybe() | st.floats(1.0, 6.0)),
                "trailing_stop_period": draw(st.integers(2, 1000)),
            },
        }
    )
