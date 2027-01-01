"""Blocks that size their own positions, pairs and forecasts
(REQ-FLOW-BLOCK-8 to -11)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.app.lab import known_years
from stonks.core.sizes import decide_for_book
from stonks.core.types import Portfolio
from stonks.features.forecasters import build_forecaster, forecaster_classes
from stonks.production.golive import PaperPeriod
from stonks.strategies.flow import FlowDocument, check
from stonks.strategies.flow.needs import needs_of
from stonks.strategies.flow.notes import notes_of
from stonks.strategies.flow.registry import get_block
from stonks.strategies.flow.rules_v1 import open_rules
from stonks.strategies.flow.values import ValuesRequest, block_values
from stonks.strategies.rule_based import RuleStrategy, _Evaluation, asks_to_short
from stonks.strategies.rules.pine.export import PineSource, export_pine
from stonks.strategies.rules.sample import synthetic_bars
from stonks.strategies.rules.series import NameBars
from stonks.strategies.rules.sizing import own_weights
from stonks.strategies.rules.spec import RuleSpec, validate_spec
from tests.unit.flow.kit import block, dip


def sized(kind: str, **settings: Any) -> dict[str, Any]:
    doc = dip()
    size = block(doc, "size")
    size.update(kind=kind, set=settings)
    if kind == "size.score":
        doc["blocks"].insert(
            2, {"id": "place", "kind": "measure.score", "v": 1, "in": {"number": "rsi"}}
        )
        size["in"]["score"] = "place"
    return doc


def pair(tickers: list[str] | None = None, **settings: Any) -> dict[str, Any]:
    return {
        "format": "stonks.flow",
        "version": 1,
        "name": "Two rivals",
        "blocks": [
            {
                "id": "names",
                "kind": "names.typed",
                "set": {"tickers": tickers or ["A.US", "B.US"]},
            },
            {"id": "pair", "kind": "decide.pairs", "set": settings, "in": {"names": "names"}},
            {"id": "size", "kind": "size.equal", "in": {"picks": "pair"}},
            {"id": "out", "kind": "targets", "in": {"weights": "size"}},
        ],
    }


def forecast(model: str = "theta") -> dict[str, Any]:
    doc = dip()
    block(doc, "rsi").update(kind="measure.forecast", set={"model": model})
    return doc


def _rules(doc: dict[str, Any]) -> RuleSpec:
    found = check(doc)
    assert not found.problems, [p.message.en for p in found.problems]
    assert found.rules is not None
    return found.rules


DOCUMENTS = {
    "calmer": sized("size.volatility", swing=0.02, period=15, most_in_one=0.4),
    "stop": sized("size.stop", risk=0.02),
    "score": sized("size.score"),
    "pair": pair(give_up_at=0.3, also_short=True),
    "pair of buys": pair(),
    "forecast": forecast(),
}


@pytest.mark.parametrize("name", DOCUMENTS)
def test_the_rules_open_as_the_same_blocks_again(name: str) -> None:
    rules = _rules(DOCUMENTS[name])
    opened = open_rules(rules.model_dump(mode="json"))
    assert opened.left_out == ()
    assert _rules(opened.document.as_json()) == rules


def test_rules_without_the_new_parts_are_written_as_before() -> None:
    said = _rules(dip()).model_dump(mode="json")
    assert "pair" not in said and "own" not in said["sizing"]


# ---- sizes ---------------------------------------------------------------------------


def _own(kind: str, **settings: Any) -> RuleSpec:
    return _rules(sized(kind, **settings))


def _split(rules: RuleSpec, measures: dict[str, float], kept: float = 0.0) -> dict[str, float]:
    return {k: round(v, 9) for k, v in own_weights(rules, list(measures.items()), kept).items()}


def test_a_jumpier_name_gets_less_money() -> None:
    rules = _own("size.volatility", swing=0.03, most_in_one=0.25)
    out = _split(rules, {"CALM.US": 0.2, "WILD.US": 0.6})
    assert out["CALM.US"] == pytest.approx(3 * out["WILD.US"])


def test_a_wider_stop_gets_less_money_and_no_name_passes_its_most() -> None:
    rules = _own("size.stop", risk=0.01, most_in_one=0.2)
    out = _split(rules, {"NEAR.US": 0.02, "FAR.US": 0.1})
    assert out == {"NEAR.US": 0.2, "FAR.US": 0.1}


@pytest.mark.parametrize("kind", ["size.volatility", "size.stop", "size.score"])
def test_sizes_never_pass_the_money_there_is(kind: str) -> None:
    rules = _own(kind, most_in_one=1.0)
    measures = {f"N{i}.US": 0.05 + i / 100 for i in range(5)}
    for kept in (0.0, 0.7, 1.0):
        assert sum(_split(rules, measures, kept).values()) <= 1.0 - kept + 1e-9


def test_a_size_from_the_stop_needs_a_stop() -> None:
    doc = sized("size.stop")
    del block(doc, "hold")["set"]["stop_loss"]
    (problem,) = check(doc).problems
    assert problem.fix is not None


def test_a_portfolio_with_other_strategies_uses_equal_parts() -> None:
    rules = _own("size.stop", risk=0.004)  # 0.4% at risk over an 8% stop: 5% in each
    strategy = RuleStrategy({"spec": rules.model_dump(mode="json")})
    at = datetime(2026, 5, 4)
    picks = [(1.0, "A.US")]

    def buys(alone: bool) -> float:
        strategy._remember(at, "A.US", _Evaluation(entry=True, exit=False, measure=0.08))
        orders = decide_for_book(
            strategy, picks, Portfolio(cash=1000.0), {"A.US": 10.0}, at, alone=alone
        )
        return sum(o.quantity * 10.0 for o in orders)

    assert buys(alone=True) == pytest.approx(50.0)
    assert buys(alone=False) == pytest.approx(200.0)


def _bars(n: int = 6, bars: int = 560) -> list[NameBars]:
    return [
        NameBars.of(f"N{i:02d}.US", synthetic_bars(bars, seed=i + 1, start="2023-01-02"))
        for i in range(n)
    ]


@pytest.mark.parametrize("kind", ["size.volatility", "size.stop", "size.score"])
def test_the_preview_says_the_size_of_each_name(kind: str) -> None:
    doc = sized(kind)
    block(doc, "buy")["set"] = {"all": [["b", ">", "c"]]}
    days = block_values(ValuesRequest(doc, _bars(), "N00.US"))
    held = next(b for b in days["blocks"] if b["id"] == "hold")["holdings"]
    assert held["held"], "the sample must hold something"
    assert set(held["weights"]) == set(held["held"])
    assert all(0 < w <= 0.25 for w in held["weights"].values())


# ---- pairs ------------------------------------------------------------------------------


@pytest.mark.parametrize("tickers", [["A.US"], ["A.US", "B.US", "C.US"], ["A.US", "A.US"]])
def test_a_pair_is_two_names(tickers: list[str]) -> None:
    assert any("exactly two stocks" in p.message.en for p in check(pair(tickers)).problems)


@pytest.mark.parametrize(
    "settings", [{"close_at": 0.2}, {"give_up_at": 0.05}, {"open_at": 0.0}, {"length": 1}]
)
def test_a_pair_that_cannot_trade_is_refused(settings: dict[str, Any]) -> None:
    assert check(pair(**settings)).rules is None


def test_only_the_block_that_says_so_asks_to_short() -> None:
    both, one = _rules(pair(also_short=True)), _rules(pair())
    assert asks_to_short({"spec": both.model_dump(mode="json")})
    assert not asks_to_short({"spec": one.model_dump(mode="json")})
    assert RuleStrategy({"spec": both.model_dump(mode="json")}).supports_short
    assert not RuleStrategy({"spec": one.model_dump(mode="json")}).supports_short


@pytest.mark.parametrize("alone", [True, False])
def test_a_short_half_left_alone_is_closed(alone: bool) -> None:
    spec = _rules(pair(also_short=True)).model_dump(mode="json")
    book = Portfolio(cash=1500.0, positions={"B.US": -50.0})
    (order,) = decide_for_book(
        RuleStrategy({"spec": spec}),
        [],
        book,
        {"A.US": 10.0, "B.US": 10.0},
        datetime(2026, 5, 4),
        alone=alone,
        may_short=True,
    )
    assert (order.side, order.ticker, order.quantity) == ("buy", "B.US", 50.0)
    assert order.position_effect == "close"


def test_a_pair_that_shorts_needs_the_borrow_check_before_real_money() -> None:
    spec = _rules(pair(also_short=True)).model_dump(mode="json")
    for params in ({"spec": spec}, {"inner_params": {"spec": spec}}):
        period = PaperPeriod(
            strategy_id="s", status="shadow", source="shadow", rows=[], trades=0, reports=[],
            params=params,
        )  # fmt: skip
        assert period.shorts


def test_a_pair_has_values_in_the_preview() -> None:
    names = _bars(2)
    answer = block_values(ValuesRequest(pair([n.ticker for n in names]), names, "N00.US"))
    hold = next(b for b in answer["blocks"] if b["id"] == "pair")
    assert hold["reason"] is None and hold["holdings"]["places"] == 1


@pytest.mark.parametrize("name", ["calmer", "pair"])
def test_tradingview_says_why_there_is_no_script(name: str) -> None:
    rules = _rules(DOCUMENTS[name])
    out = export_pine(rules, PineSource("t", "draft, version 1", date(2026, 12, 30)))
    assert out.script is None
    assert {n.id for n in out.refused} & {"own_sizes", "a_pair"}


# ---- forecasts -----------------------------------------------------------------------------

TRAINED = [n for n, c in forecaster_classes().items() if c.pretrained]


def test_only_installed_models_are_offered(monkeypatch: pytest.MonkeyPatch) -> None:
    found = get_block("measure.forecast", 1)
    assert found is not None
    for name in TRAINED:
        monkeypatch.setattr(forecaster_classes()[name], "requires", ("no_such_package",))
        assert not found.offers("model", name)
        (problem,) = check(forecast(name)).problems
        assert "not installed" in problem.message.en
        monkeypatch.setattr(
            forecaster_classes()[name], "unavailable_reason", classmethod(lambda cls: None)
        )
        assert found.offers("model", name)
    assert found.offers("model", "theta")


@pytest.mark.parametrize("model", TRAINED)
def test_a_trained_model_shows_the_last_day_it_may_know(model: str) -> None:
    found = get_block("measure.forecast", 1)
    assert found is not None
    cutoff = forecaster_classes()[model].cutoff()
    assert isinstance(cutoff, date)
    assert str(cutoff) in found.settings["model"].choices[model].en
    document = open_rules(_rules(forecast()).model_dump(mode="json")).document.as_json()
    next(b for b in document["blocks"] if b["kind"] == "measure.forecast")["set"]["model"] = model
    (note,) = notes_of(FlowDocument.model_validate(document))
    assert note.known_until == str(cutoff) and str(cutoff) in note.text.el


def test_a_simple_model_learned_from_nothing_else() -> None:
    assert notes_of(FlowDocument.model_validate(forecast())) == []


def test_the_lab_hears_which_models_the_rules_ask() -> None:
    spec = _rules(forecast()).model_dump(mode="json")
    assert RuleStrategy.forecast_models({"spec": spec}) == ("theta",)
    assert RuleStrategy.forecast_models({}) == ()
    assert needs_of(check(forecast())).models == ("theta",)


def test_a_model_stonks_does_not_have_is_refused() -> None:
    assert check(forecast("crystal_ball")).rules is None
    spec = _rules(forecast()).model_dump(mode="json")
    spec["indicators"][0]["model"] = "crystal_ball"
    with pytest.raises(ValueError, match="crystal_ball"):
        validate_spec(spec)


@pytest.mark.parametrize("model", [n for n, c in forecaster_classes().items() if not c.pretrained])
def test_many_forecasts_at_once_are_the_same_as_one_by_one(model: str) -> None:
    rng = np.random.default_rng(3)
    closes = 80 * np.exp(np.cumsum(rng.normal(0, 0.02, (40, 64)), axis=1))
    forecaster = build_forecaster(model)
    together = forecaster.expected_returns({"close": closes}, 5)
    alone = [forecaster.expected_returns({"close": closes[i : i + 1]}, 5)[0] for i in range(40)]
    assert together.tolist() == alone
    said = [
        f.log_return()
        for f in forecaster.predict_batch([pd.DataFrame({"close": c}) for c in closes], 5)
    ]
    assert np.allclose(together, said, atol=1e-12)


@pytest.mark.parametrize("model", TRAINED)
def test_a_result_before_the_cutoff_says_the_model_may_know_the_years(model: str) -> None:
    cutoff = forecaster_classes()[model].cutoff()
    assert cutoff is not None
    spec = _rules(forecast()).model_dump(mode="json")
    spec["indicators"][0]["model"] = model
    strategy = RuleStrategy({"spec": spec})
    found = known_years(strategy, strategy.params, cutoff)
    assert found is not None and (found.model, found.until) == (model, cutoff)
    assert known_years(strategy, strategy.params, cutoff + timedelta(days=1)) is None


def test_other_strategies_know_no_years() -> None:
    strategy = RuleStrategy({"spec": _rules(forecast()).model_dump(mode="json")})
    assert known_years(strategy, strategy.params, date(2000, 1, 3)) is None
