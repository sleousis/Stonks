"""The public engine benchmark (REQ-LEAD-SPEED-1 and -2)."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from tools.engine_bench import cli
from tools.engine_bench.cases import CASES, CostRule
from tools.engine_bench.compare import VALUE_TOLERANCE, EngineResult, compare, trade_digest
from tools.engine_bench.data import read_bars, stamps, write_bars
from tools.engine_bench.engines import engines, nautilus
from tools.engine_bench.rule import Trade, run_rule

REQUIRED = ("stonks", "nautilus", "lean")


def _ran(name: str, values=(1_000_000.0,), digest="abc", count=3) -> EngineResult:
    return EngineResult(
        name, "ran", seconds=1.0, final_values=tuple(values), trade_digest=digest, trade_count=count
    )


# ---- the cases -------------------------------------------------------------------


def test_the_three_cases_are_the_requirement_sizes():
    assert CASES["daily_ma"].tickers == 500 and CASES["daily_ma"].bars == 20 * 252
    assert CASES["minute_ma"].tickers == 50 and CASES["minute_ma"].bars == 252 * 390
    assert CASES["minute_ma"].interval == "1m"
    assert CASES["sweep"].trials == 1_000


def test_sweep_trials_are_distinct_and_valid():
    params = CASES["sweep"].trial_params()
    assert len(params) == 1_000 == len(set(params))
    assert all(1 < fast < slow for fast, slow in params)
    assert max(slow for _, slow in params) + 20 <= CASES["sweep"].bars


def test_scaling_keeps_the_rule_and_shrinks_the_data():
    small = CASES["daily_ma"].scaled(0.01)
    assert small.tickers == 5 and small.bars >= small.slow + 20
    assert small.slot == pytest.approx(small.capital * 0.9 / 5)
    assert CASES["daily_ma"].scaled(1.0) is CASES["daily_ma"]


def test_bars_are_the_same_on_every_run(tmp_path):
    case = CASES["minute_ma"].scaled(0.01)
    a = read_bars(write_bars(case, tmp_path / "a"))
    b = read_bars(write_bars(case, tmp_path / "b"))
    assert a.keys() == b.keys()
    for ticker in a:
        pd.testing.assert_frame_equal(a[ticker], b[ticker])
    when = stamps(case)
    assert len(when) == case.bars and when.is_monotonic_increasing
    assert (when.hour * 60 + when.minute).min() >= 14 * 60 + 30


# ---- the verdict (REQ-LEAD-SPEED-2) -------------------------------------------------


def test_a_case_counts_when_trades_match_and_values_are_close():
    near = 1_000_000.0 * (1 + VALUE_TOLERANCE / 2)
    verdict = compare(
        {"stonks": _ran("stonks"), "nautilus": _ran("nautilus", (near,)), "lean": _ran("lean")},
        REQUIRED,
    )
    assert verdict.comparable, verdict.reason


def test_a_missing_engine_is_not_comparable_with_its_reason():
    results = {
        "stonks": _ran("stonks"),
        "nautilus": EngineResult("nautilus", "not_run", reason="not installed"),
        "lean": _ran("lean"),
    }
    verdict = compare(results, REQUIRED)
    assert not verdict.comparable
    assert verdict.reason == "nautilus did not run: not installed"
    assert compare({"stonks": _ran("stonks")}, REQUIRED).reason == "nautilus, lean not run"
    assert not compare({"stonks": _ran("stonks")}, ("stonks",)).comparable


def test_other_trades_or_far_values_are_not_comparable():
    other = compare(
        {"stonks": _ran("stonks"), "nautilus": _ran("nautilus", digest="x"), "lean": _ran("lean")},
        REQUIRED,
    )
    assert not other.comparable and "other trades" in other.reason
    far = 1_000_000.0 * (1 + VALUE_TOLERANCE * 2)
    apart = compare(
        {"stonks": _ran("stonks"), "nautilus": _ran("nautilus", (far,)), "lean": _ran("lean")},
        REQUIRED,
    )
    assert not apart.comparable and "differ by" in apart.reason


def test_the_trade_digest_ignores_order_and_float_noise():
    a = [
        Trade("2026-01-02T00:00:00", "A", "buy", 3.0),
        Trade("2026-01-05T00:00:00", "A", "sell", 3.0),
    ]
    b = [Trade("2026-01-05T00:00:00", "A", "sell", 3.0000000001), a[0]]
    assert trade_digest(a) == trade_digest(b)
    assert trade_digest(a) != trade_digest(a[:1])


# ---- the engines ----------------------------------------------------------------------


def test_engines_are_discovered_in_table_order():
    assert list(engines())[:3] == ["stonks", "nautilus", "lean"]


def test_an_engine_that_cannot_run_says_why():
    registry = engines()
    assert registry["lean"].missing()
    assert registry["stonks"].missing() is None


def test_nautilus_runs_only_in_its_pinned_version(monkeypatch):
    engine = nautilus.NautilusEngine()
    monkeypatch.setattr(nautilus.importlib.util, "find_spec", lambda _name: None)
    assert f"nautilus_trader=={nautilus.PINNED}" in (engine.missing() or "")
    monkeypatch.setattr(nautilus.importlib.util, "find_spec", lambda _name: object())
    monkeypatch.setattr(nautilus, "package_version", lambda _name: "9.9.9")
    assert "9.9.9" in (engine.missing() or "")
    monkeypatch.setattr(nautilus, "package_version", lambda _name: nautilus.PINNED)
    assert engine.missing() is None


@pytest.mark.skipif(
    engines()["nautilus"].missing() is not None, reason="the pinned NautilusTrader is not installed"
)
@pytest.mark.parametrize(
    ("case_id", "scale"), [("daily_ma", 0.03), ("minute_ma", 0.02), ("sweep", 0.004)]
)
def test_nautilus_makes_the_trades_of_the_written_rule(tmp_path, case_id, scale):
    """Run with ``uv run --with nautilus_trader==<PINNED> pytest``."""
    case = CASES[case_id].scaled(scale)
    cost = CostRule(fee_per_order=1.0)
    bars = write_bars(case, tmp_path / "bars")
    engine = engines()["nautilus"]
    engine.prepare(case, bars, tmp_path / "work")
    runs = engine.run(case, tmp_path / "work", cost)
    assert len(runs) == len(case.trial_params())
    for run, (fast, slow) in zip(runs, case.trial_params(), strict=True):
        expected = run_rule(case, read_bars(bars), cost, fast, slow)
        assert len(expected.trades) > 4
        assert run.trades == expected.trades
        assert run.final_value == pytest.approx(expected.final_value, rel=VALUE_TOLERANCE)


@pytest.mark.parametrize("case_id", ["daily_ma", "minute_ma"])
def test_stonks_makes_the_trades_of_the_written_rule(tmp_path, case_id):
    case = CASES[case_id].scaled(0.03 if case_id == "daily_ma" else 0.003)
    cost = CostRule(fee_per_order=1.0)
    bars = write_bars(case, tmp_path / "bars")
    engine = engines()["stonks"]
    engine.prepare(case, bars, tmp_path / "work")
    [run] = engine.run(case, tmp_path / "work", cost)
    expected = run_rule(case, read_bars(bars), cost)
    assert len(expected.trades) > 4
    assert run.trades == expected.trades
    assert run.final_value == pytest.approx(expected.final_value, rel=1e-9)


def test_the_command_writes_a_not_comparable_result_while_rivals_are_missing(tmp_path):
    out = tmp_path / "result.json"
    code = cli.main(["run", "--cases", "sweep", "--scale", "0.002", "--out", str(out)])
    assert code == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["full"] is False and result["seed"]
    assert {"platform", "cpus", "python"} <= set(result["machine"])
    [case] = result["cases"]
    assert case["verdict"] == "not comparable"
    assert case["reason"].startswith("nautilus did not run")
    stonks = case["engines"][0]
    assert stonks["status"] == "ran" and stonks["version"]
    assert stonks["seconds"] > 0 and stonks["bars_per_second"] > 0
    assert len(stonks["final_values"]) == case["trials"] == 2
    assert stonks["trade_count"] > 0
    assert stonks["peak_memory_mb"] is None or stonks["peak_memory_mb"] > 0
