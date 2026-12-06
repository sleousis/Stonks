"""The playbook engine of ``investments_swing`` end to end (design 7,
INTEGRATION): a golden run with the playbook defaults, the equivalence of
the playbook engine with classic values to the classic engine, and the
order-level rules (limit buys at the maximum entry, C7 and R-553-1; the
decision context, R-1641-1 and R-1154-1).

Regenerate the playbook golden only for an intended change of behaviour:

    uv run python tests/unit/test_investments_swing_playbook.py
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from stonks.lab.catalog import strategy_catalog
from stonks.strategies.examples._swing_presets import classic_values
from stonks.strategies.examples.investments_swing import InvestmentsSwing
from tests.unit.test_investments_swing_golden import (
    GOLDEN,
    PARAMS,
    _close,
    build_lake,
    compute_outputs,
)

PLAYBOOK_GOLDEN = GOLDEN.parent / "investments_swing_playbook_golden.json"
#: The classic golden's loosened thresholds on the playbook defaults.
PLAYBOOK_PARAMS: dict[str, Any] = {k: v for k, v in PARAMS.items() if k != "rule_preset"}


class _PlaybookWithClassicValues(InvestmentsSwing):
    """The playbook engine forced on, for the equivalence test only."""

    _force_engine = "playbook"


class _Recording(InvestmentsSwing):
    """Keeps every order ``decide`` returns."""

    orders: list[Any] = []

    def decide(self, my_picks, portfolio, prices, as_of):
        out = super().decide(my_picks, portfolio, prices, as_of)
        type(self).orders.extend(out)
        return out


@pytest.fixture(scope="module")
def golden_lake(tmp_path_factory):
    lake = build_lake(tmp_path_factory.mktemp("swing_playbook") / "lake.duckdb")
    yield lake
    lake.close()


def test_the_default_runs_the_playbook_engine():
    s = InvestmentsSwing(dict(PLAYBOOK_PARAMS))
    assert s.params["rule_preset"] == "playbook"
    assert s._engine == "playbook"
    assert strategy_catalog()["investments_swing"] is InvestmentsSwing


def test_playbook_backtest_matches_its_golden_run(golden_lake):
    golden = json.loads(PLAYBOOK_GOLDEN.read_text())
    actual = json.loads(json.dumps(compute_outputs(golden_lake, PLAYBOOK_PARAMS)))
    assert actual.keys() == golden.keys()
    for name in golden:
        assert _close(actual[name], golden[name]), name


def test_playbook_golden_is_not_trivial():
    golden = json.loads(PLAYBOOK_GOLDEN.read_text())
    assert len(golden["fills"]) >= 6
    assert len({round(v, 6) for _, v in golden["equity"]}) > 20


def test_playbook_engine_with_classic_values_equals_the_classic_engine(golden_lake):
    """Design 3.4: the playbook engine with every switch at its classic
    value gives the classic fills, trades, positions and equity."""
    params = {**dict(classic_values()), **PARAMS}
    golden = json.loads(GOLDEN.read_text())
    actual = json.loads(
        json.dumps(compute_outputs(golden_lake, params, cls=_PlaybookWithClassicValues))
    )
    for name in golden:
        assert _close(actual[name], golden[name]), name


def test_buys_are_limits_at_the_maximum_entry_with_a_decision_context(golden_lake):
    """C7, R-553-1, R-1676-1: a buy never pays more than the plan's maximum
    entry; R-1641-1, R-1154-1: it carries its setup, plan and verdicts."""
    _Recording.orders = []
    compute_outputs(golden_lake, PLAYBOOK_PARAMS, cls=_Recording)
    buys = [o for o in _Recording.orders if o.side == "buy"]
    assert buys, "the playbook golden run buys"
    for o in buys:
        ctx = o.decision_context
        assert o.order_type == "limit"
        assert o.limit_price == ctx["max_entry"]
        assert ctx["stop"] < ctx["max_entry"]
        assert ctx["targets"][0] > ctx["max_entry"]
        assert ctx["setup"]
        assert set(ctx["verdicts"]) == {
            "swing_framework",
            "breakout",
            "oversold_rebound",
            "minervini",
        }
        json.dumps(ctx)


def test_market_buys_when_the_fill_policy_ignores_the_maximum(golden_lake):
    _Recording.orders = []
    compute_outputs(golden_lake, {**PLAYBOOK_PARAMS, "max_fill_policy": "ignore"}, cls=_Recording)
    buys = [o for o in _Recording.orders if o.side == "buy"]
    assert buys
    assert all(o.order_type == "market" and o.limit_price is None for o in buys)


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        lake = build_lake(Path(tmp) / "lake.duckdb")
        try:
            outputs = compute_outputs(lake, PLAYBOOK_PARAMS)
        finally:
            lake.close()
    PLAYBOOK_GOLDEN.write_text(json.dumps(outputs, indent=1, sort_keys=True) + "\n")
    print(f"wrote {PLAYBOOK_GOLDEN}: {len(outputs['fills'])} fills")  # noqa: T201


def test_the_run_calendar_gives_the_event_arrays_of_the_context(golden_lake):
    """The engine reads the earnings schedule once per run; its arrays
    equal ``_swing_events.event_arrays`` (C17, C18) bar for bar."""
    import numpy as np
    import pandas as pd

    from stonks.strategies.examples._swing_events import event_arrays
    from stonks.strategies.examples._swing_playbook import _CalendarCache
    from tests.unit.test_investments_swing_golden import DAYS, TICKERS

    cache = _CalendarCache(golden_lake)
    seen = 0
    stamps = pd.DatetimeIndex(DAYS).to_numpy(dtype="datetime64[ns]")
    for ticker in TICKERS[:6]:
        for end in (300, 420, 555, 640, 799):
            window = stamps[end - 260 : end + 1]
            as_of = pd.Timestamp(window[-1]).to_pydatetime()
            want = event_arrays(golden_lake, ticker, window, as_of)
            got = cache.arrays(ticker, window, as_of)
            np.testing.assert_array_equal(got[0], want[0])
            np.testing.assert_array_equal(got[1], want[1])
            seen += int(want[1].any() or np.isfinite(want[0]).any())
    assert seen > 0


def test_a_decision_does_not_see_bars_after_its_day(tmp_path):
    """P12 for the playbook engine end to end: deleting every bar after day
    D changes nothing the strategy says on D (scores, actions, plans)."""
    from datetime import datetime

    full = build_lake(tmp_path / "full.duckdb")
    cut = build_lake(tmp_path / "cut.duckdb")
    try:
        day = datetime(2025, 6, 16)
        cut.con.execute("DELETE FROM bars WHERE timestamp > ?", [day])
        from tests.unit.test_investments_swing_golden import TICKERS

        def ask(lake):
            s = InvestmentsSwing(dict(PLAYBOOK_PARAMS, universe=",".join(TICKERS)))
            scores = {t: s.estimate_return(t, day, lake) for t in TICKERS}
            ev = s._pb_last
            assert ev is not None
            # repr: a plan's NaN fields never compare equal
            states = {t: (o.action, repr(o.held) if o.held else None) for t, o in ev.states.items()}
            return scores, states, sorted(ev.entries)

        a, b = ask(full), ask(cut)
        assert a[2] == b[2]
        for t in a[1]:
            assert a[1][t] == b[1][t], t
        assert a[0] == b[0]
    finally:
        full.close()
        cut.close()


def test_supplementary_setups_are_never_called_initial_breakouts(golden_lake):
    """R-1710-1, R-1805-1, R-1835-1: only the primary breakout setups may
    label a plan an initial breakout; supplementary setups carry their own
    label in every plan and every order."""
    from datetime import datetime

    import numpy as np

    from stonks.core.interval import Interval
    from stonks.strategies.examples._swing_setups import (
        indicator_needs,
        instantiate,
        scan_plans,
        setup_classes,
    )
    from stonks.strategies.examples._swing_setups._indicators import build_banks
    from stonks.strategies.examples._swing_types import Bars, ScanInputs
    from tests.unit.test_investments_swing_golden import TICKERS

    ids = [c.id for c in setup_classes()]
    primary = {"breakout", "range_breakout"}
    s = InvestmentsSwing(dict(PLAYBOOK_PARAMS, setups=",".join(ids)))
    cache = s._bar_caches.for_lake(golden_lake)
    cols = ("open", "high", "low", "close", "volume")
    windows = []
    for t in TICKERS:
        stamps, c = cache.last_n_arrays(t, Interval.DAY_1, datetime(2026, 1, 1), 10_000, cols)
        windows.append(Bars(stamps, c["open"], c["high"], c["low"], c["close"], c["volume"]))
    banks = build_banks(windows, indicator_needs(ids, s.params), s.params)
    labels: dict[str, set[str]] = {}
    for bars, ind in zip(windows, banks, strict=True):
        n = len(bars)
        inputs = ScanInputs(None, None, np.zeros(n, bool), np.zeros(n, bool), s._warm - 1)
        for plan in scan_plans(instantiate(ids, s.params), bars, ind, inputs):
            for p in (plan, *(plan.alternates if plan else ())):
                if p is not None:
                    labels.setdefault(p.setup, set()).add(p.label)
    assert len(labels) >= 4, labels
    for setup, found in labels.items():
        if setup not in primary:
            assert not any("initial breakout" in label for label in found), (setup, found)


def _decide_with(state, params):
    """``decide`` on a hand-made evaluation of one held name ``H.US``."""
    from datetime import datetime

    from stonks.core.types import Portfolio
    from stonks.strategies.examples._swing_playbook import PlaybookEvaluation
    from stonks.strategies.examples._swing_types import SectorView

    at = datetime(2025, 6, 30, 21)
    s = InvestmentsSwing(params)
    s._pb_last = PlaybookEvaluation(
        at=at,
        states={"H.US": state},
        scores={"H.US": 0.5},
        entries={},
        sectors=SectorView(leaders=(), ticker_etf={}, proxied=frozenset(), etf_returns={}),
    )
    book = Portfolio(cash=100_000.0, positions={"H.US": 300.0})
    return s.decide([(0.5, "H.US")], book, {"H.US": 112.0}, at)


def _held_state(action, setup="breakout"):
    from stonks.strategies.examples._swing_types import Held, Outcome, Plan

    plan = Plan(
        setup=setup, family="breakout", label="t", bar=0, signal_bar=0, entry=100.0,
        max_entry=100.0, stop=95.0, targets=(110.0,), pivot=99.0,
    )  # fmt: skip
    return Outcome(action, Held(plan, 0, fill=100.0, risk=5.0, stop=104.0), 5)


def test_a_partial_sells_the_plan_share_not_a_universal_one():
    orders = _decide_with(_held_state("partial", setup="daily_flag"), {})
    assert [o.side for o in orders] == ["sell"]
    assert orders[0].quantity == pytest.approx(100.0)  # 1/3 of 300 (R-163-1)
    classic_share = _decide_with(_held_state("partial"), {"partial_policy": "all"})
    assert classic_share[0].quantity == pytest.approx(150.0)


def test_an_add_buys_a_tranche_sized_on_the_raised_stop():
    """C9: the replay's add is sent as a buy (R-556-1, R-896-1)."""
    orders = _decide_with(_held_state("add"), {"allow_adds": True})
    buys = [o for o in orders if o.side == "buy"]
    assert len(buys) == 1 and buys[0].quantity > 0
    assert ":add:" in buys[0].client_id
