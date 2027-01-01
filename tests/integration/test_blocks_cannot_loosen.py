"""No block can loosen or switch off a limit, a risk rule, a halt, the paper
period or a go-live check (REQ-FLOW-TEST-4).

The sizes here are as greedy as each block allows. Whatever the strategy
asks, the portfolio's own checks have the last word.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import pytest

from stonks.config import GoLivePolicy
from stonks.core.types import Portfolio
from stonks.portfolio.pipeline import BookInput, MarketView, build_orders
from stonks.portfolio.settings import ConstructionSettings
from stonks.production.golive import evaluate_golive
from stonks.production.halts import trip_halt
from stonks.production.risk import RiskPolicy
from stonks.production.tick import TickPlan, TickSettings, run_tick
from stonks.store.lake import DuckDBLake
from stonks.strategies.flow import block_registry, check
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules.spec import RuleSpec
from tests.fixtures.governance import seed_status
from tests.integration.test_rule_entry_parity import SPECS, TICKERS, lake  # noqa: F401
from tests.paper_seed import make_env, oos
from tests.unit.flow.test_flow_sizing import pair, sized

DAY = date(2025, 9, 10)
AT = datetime(2025, 9, 10)

GREEDY = {
    "size.volatility": {"swing": 1.0, "period": 2, "most_in_one": 1.0},
    "size.stop": {"risk": 0.1, "most_in_one": 1.0},
    "size.score": {"most_in_one": 1.0},
}
OWN = {
    "volatility": {"kind": "volatility", "swing": 1.0, "period": 2, "cap": 1.0},
    "stop": {"kind": "stop", "risk": 0.1, "cap": 1.0},
    "score": {"kind": "score", "by": "place", "cap": 1.0},
}


def _greedy(kind: str) -> dict[str, Any]:
    spec = {**SPECS[f"size_{kind}"]}
    spec["sizing"] = {"max_positions": 2, "allocation": 1.0, "own": OWN[kind]}
    return spec


def _always_buys(spec: dict[str, Any]) -> dict[str, Any]:
    spec["entry"] = {
        "type": "compare",
        "left": {"type": "indicator", "id": "close"},
        "op": ">",
        "right": {"type": "constant", "value": 0},
    }
    return spec


@pytest.mark.parametrize("kind", list(OWN))
def test_a_greedy_size_is_still_cut_to_the_limits(lake: DuckDBLake, kind: str) -> None:  # noqa: F811
    strategy = RuleStrategy({"spec": _always_buys(_greedy(kind))})
    scores = {t: strategy.estimate_return(t, AT, lake) for t in TICKERS}
    signals = {t: s for t, s in scores.items() if s is not None}
    assert signals
    prices = dict.fromkeys(TICKERS, 100.0)

    def spent(risk: RiskPolicy | None) -> dict[str, float]:
        result = build_orders(
            {strategy.id: signals},
            BookInput(
                portfolio=Portfolio(cash=10_000.0),
                construction=ConstructionSettings(method="single_winner"),
                risk=risk,
            ),
            MarketView(as_of=AT, prices=prices),
            strategies=lambda _sid: strategy,
        )
        return {o.ticker: o.quantity * 100.0 for o in result.orders if o.side == "buy"}

    free = spent(None)
    assert max(free.values()) > 1_000.0, "the block must ask for more than the limit"
    limited = spent(RiskPolicy(max_weight_per_ticker=0.05))
    assert limited and max(limited.values()) <= 500.0 + 1e-6


@pytest.mark.parametrize("kind", list(OWN))
def test_stop_trading_stops_own_sizes_too(lake: DuckDBLake, tmp_path, kind: str) -> None:  # noqa: F811
    def bought(stopped: bool) -> int:
        folder = tmp_path / str(stopped)
        folder.mkdir()
        state, registry = make_env(folder)
        try:
            sid = registry.register(
                RuleStrategy({"spec": _always_buys(_greedy(kind))}), reports=[oos(0.5)]
            )
            seed_status(registry, sid, "active")
            if stopped:
                trip_halt(
                    state, "kill", reason="test", actor="test", scope="global", halt="all", on=DAY
                )
            settings = TickSettings(universe=TICKERS, initial_cash=100_000.0, risk=RiskPolicy())
            run_tick(state, lake, registry, settings, as_of=DAY, plan=TickPlan.default(settings))
            return int(state.sql("SELECT COUNT(*) AS n FROM fills")[0]["n"])
        finally:
            state.close()

    assert bought(stopped=False) > 0
    assert bought(stopped=True) == 0


@pytest.mark.parametrize("kind", list(OWN))
def test_the_paper_period_and_the_checks_are_the_same_for_any_size(tmp_path, kind: str) -> None:
    def checks(folder: str, spec: dict[str, Any]) -> list[tuple]:
        (tmp_path / folder).mkdir()
        state, registry = make_env(tmp_path / folder)
        try:
            sid = registry.register(RuleStrategy({"spec": spec}), reports=[oos(0.5)])
            seed_status(registry, sid, "shadow")
            report = evaluate_golive(state, registry, sid, GoLivePolicy())
            assert not report.passed
            return [(c.name, c.limit, c.passed) for c in report.checks]
        finally:
            state.close()

    assert checks("own", _greedy(kind)) == checks("equal", SPECS["stop_loss"])


def test_rules_have_no_place_for_a_limit_a_halt_or_a_check() -> None:
    """The parts of a strategy are these and nothing else, so a document that
    names a limit of the portfolio is refused."""
    assert set(RuleSpec.model_fields) == {
        *("version", "name", "description", "hypothesis", "interval", "universe", "indicators"),
        *("entry", "exit", "exit_when_entry_false", "rank", "sizing", "risk", "pair"),
        *("tunables", "regime", "breadth", "schedule", "blocks", "off"),
    }
    policies = [RiskPolicy, GoLivePolicy, ConstructionSettings]
    outside = {name for policy in policies for name in policy.model_fields}
    for kind, found in block_registry().items():
        names = {f.alias or n for n, f in found.Settings.model_fields.items()}
        assert not names & outside, kind


@pytest.mark.parametrize("kind", list(GREEDY))
@pytest.mark.parametrize(
    "extra", [{"max_weight_per_ticker": 1.0}, {"allow_short": True}, {"kill_switch": False}]
)
def test_a_setting_that_names_a_limit_is_refused(kind: str, extra: dict[str, Any]) -> None:
    assert check(sized(kind, **GREEDY[kind])).rules is not None
    assert check(sized(kind, **GREEDY[kind], **extra)).rules is None


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -0.5, 0.0, 1.5])
@pytest.mark.parametrize("kind", list(GREEDY))
def test_a_size_that_makes_no_sense_never_compiles(kind: str, bad: float) -> None:
    assert check(sized(kind, most_in_one=bad)).rules is None


def test_a_pair_that_shorts_only_buys_where_the_portfolio_says_no() -> None:
    rules = check(pair(also_short=True)).rules
    assert rules is not None
    strategy = RuleStrategy({"spec": rules.model_dump(mode="json")})
    for allowed in (False, True):
        result = build_orders(
            {strategy.id: {"A.US": 0.1}},
            BookInput(
                portfolio=Portfolio(cash=10_000.0),
                construction=ConstructionSettings(method="single_winner"),
                allow_short=allowed,
            ),
            MarketView(as_of=AT, prices={"A.US": 10.0, "B.US": 20.0}),
            strategies=lambda _sid: strategy,
        )
        sides = {o.ticker: o.side for o in result.orders}
        assert sides == ({"A.US": "buy", "B.US": "sell"} if allowed else {"A.US": "buy"})
