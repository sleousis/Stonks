"""The real-money record (docs/requirements/lead.md, Gap 1): three returns
per session with missing ones kept as missing (REQ-LEAD-GAP-1), the frozen
expectation (REQ-LEAD-GAP-5), the events (REQ-LEAD-GAP-6) and the view
that holds them with one phrase and proof (REQ-LEAD-GAP-2 to -4)."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from stonks.accounts.audit import AuditLog
from stonks.app.live_record import build_record_view
from stonks.core.clock import FixedClock
from stonks.core.protocols import SurvivalReport
from stonks.core.types import Portfolio as Book
from stonks.insights.return_gap import PARTS, SessionSplit
from stonks.production.live.expectation import (
    ExpectedStrategy,
    build_expectation,
    freeze_expectation,
    frozen_expectations,
)
from stonks.production.live.gap_sessions import store_gap_days
from stonks.production.live.gates import GateDay, record_gate_day
from stonks.production.live.record import (
    NO_EXPECTATION,
    NO_GATE_DAY,
    NO_LIVE,
    NO_START_RATE,
    BacktestReplay,
    compute_record_day,
    first_live_day,
    lake_backtest_runner,
    record_days,
    record_series,
    session_returns,
    start_book,
)
from stonks.production.live.record_events import record_events
from stonks.production.live.stages import change_stage
from stonks.store.lake import DuckDBLake

PF = "pf_default"
D1, D2, D3 = date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 16)


def _at(day: date, hour: int = 12) -> FixedClock:
    return FixedClock(datetime(day.year, day.month, day.day, hour, 0, tzinfo=UTC))


def _to_live(state, day: date = D1) -> None:
    for s in ("gateway_readonly", "broker_paper", "live_small"):
        change_stage(state, PF, s, actor="user:o", reason="up",
                     gate_report={"target": s, "passed": True}, clock=_at(day))  # fmt: skip


def _gate(state, day, live=None, model=None):
    record_gate_day(
        state, GateDay(PF, day, "live_small", live_return=live, model_return=model, computed_at="x")
    )


def _snapshot(state, day, cash, positions):
    state.execute(
        "INSERT INTO portfolio_snapshots (tick_id, portfolio_id, as_of, taken_at, cash,"
        " positions_json, total_value) VALUES (NULL, ?, ?, ?, ?, ?, ?)",
        [PF, day.isoformat(), f"{day.isoformat()}T21:00:00+00:00", cash,
         json.dumps(positions), cash + 1000.0],
    )  # fmt: skip


def _expect(state, *, low=-0.10, high=0.30, drop=0.20):
    reports = [
        SurvivalReport("oos", True, {"cagr_oos": 0.12, "turnover_annual": 4.0,
                                     "cost_drag_annual": 0.004}),
        SurvivalReport("mc_trades", True, {"p05_return": low, "p95_return": high,
                                           "p95_max_dd": drop}),
    ]  # fmt: skip
    exp = build_expectation(
        PF, D1, [(ExpectedStrategy("mom", 1.0, "auto", version=3), reports)], {"limits": {}}
    )
    freeze_expectation(state, exp, clock=_at(D1, 13))
    return exp


class FakeReplay:
    def __init__(self, returns=None, reason=None):
        self.returns_ = returns or {}
        self.reason = reason
        self.asked: list[tuple[date, date]] = []

    def returns(self, state, portfolio_id, first_day, day):
        self.asked.append((first_day, day))
        return self.reason if self.reason is not None else self.returns_


# ---- REQ-LEAD-GAP-1 ---------------------------------------------------------------


def test_three_returns_for_the_same_session(state):
    _to_live(state)
    _gate(state, D2, live=0.01, model=0.012)
    replay = FakeReplay({D2: 0.011})
    (row,) = record_days(state, D2, replay=replay, clock=_at(D2, 22))
    assert (row.live_return, row.model_return, row.replay_return) == (0.01, 0.012, 0.011)
    assert row.live_missing is row.model_missing is row.replay_missing is None
    assert replay.asked == [(D1, D2)]  # from the first live day
    assert record_series(state, PF) == [row]


def test_a_missing_return_is_stored_with_its_reason_never_as_zero(state):
    _to_live(state)
    _gate(state, D2, live=None, model=0.01)
    row = compute_record_day(state, PF, D2, replay=FakeReplay(), stage="live_small")
    assert row.live_return is None and row.live_missing == NO_LIVE
    assert row.replay_return is None and row.replay_missing
    none = compute_record_day(state, PF, D3, replay=FakeReplay(reason=NO_EXPECTATION),
                              stage="live_small")  # fmt: skip
    assert none.live_missing == none.model_missing == NO_GATE_DAY
    assert none.replay_missing == NO_EXPECTATION
    with pytest.raises(sqlite3.IntegrityError):  # a value and a reason never both
        state.execute(
            "INSERT INTO live_record_days (portfolio_id, session_date, stage, live_return,"
            " live_missing, model_missing, replay_missing, computed_at)"
            " VALUES (?, '2026-12-20', 'live_small', 0.0, 'x', 'x', 'x', 'x')",
            [PF],
        )


def test_a_replay_that_fails_is_missing_with_its_reason(state):
    _to_live(state)

    class Broken:
        def returns(self, *a):
            raise RuntimeError("no bars")

    row = compute_record_day(state, PF, D2, replay=Broken(), stage="live_small")
    assert row.replay_return is None and "no bars" in row.replay_missing


def test_paper_portfolios_store_nothing(state):
    assert record_days(state, D2, replay=FakeReplay()) == []


def test_a_demotion_and_a_second_promotion_keep_the_first_live_day(state):
    _to_live(state, D1)
    change_stage(state, PF, "broker_paper", actor="u", reason="down", clock=_at(D2))
    change_stage(state, PF, "live_small", actor="u", reason="up again",
                 gate_report={"target": "live_small", "passed": True}, clock=_at(D3))  # fmt: skip
    assert first_live_day(state, PF) == D1


def test_the_backtest_replay_runs_the_frozen_versions_from_the_first_live_book(state):
    _to_live(state)
    _snapshot(state, D1, 500.0, {"SPY.US": 2.0})
    _expect(state)
    seen = {}

    def load(s):
        seen["loaded"] = (s.strategy_id, s.version)
        return object()

    def run(strategies, weights, book, first, day, currency):
        seen["book"], seen["window"], seen["currency"] = book, (first, day), currency
        return [D1, D2, D3], [1000.0, 1010.0, 999.9]

    got = BacktestReplay(load, run).returns(state, PF, D1, D3)
    assert seen["loaded"] == ("mom", 3)
    assert seen["book"] == Book(cash=500.0, positions={"SPY.US": 2.0})
    assert seen["window"] == (D1, D3)
    base = state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [PF])[0]
    assert seen["currency"] == base["base_currency"]
    assert got[D2] == pytest.approx(0.01) and got[D3] == pytest.approx(999.9 / 1010 - 1)


def test_the_replay_never_counts_a_holding_without_a_rate_as_nothing(state, tmp_path):
    """The book is in one currency and holds a share in another. With no rate
    on its first day the share would count as 0 and then jump to its value."""
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    lake.upsert_prices(
        pd.DataFrame(
            {
                "ticker": "SPY.US",
                "date": [D1, D2, D3],
                "open": 100.0,
                "high": 100.0,
                "low": 100.0,
                "close": 100.0,
                "adj_close": 100.0,
                "volume": 1000,
            }
        )
    )
    lake.con.execute(
        "INSERT INTO instruments (id, asset_class, currency) VALUES ('SPY.US', 'equity', 'USD')"
    )

    def rate(day):
        lake.con.execute(
            "INSERT INTO fx_rates (base_currency, quote_currency, observation_date, rate, source)"
            " VALUES ('EUR', 'USD', ?, 1.25, 'test')",
            [day],
        )

    run = lake_backtest_runner(lake, ["SPY.US"])
    book = Book(cash=500.0, positions={"SPY.US": 2.0})
    never = SimpleNamespace(
        id="never",
        applicable_asset_classes=("equity",),
        estimate_return=lambda *a: None,
        decide=lambda *a: [],
    )
    rate(D2)
    assert run([never], [1.0], book, D1, D3, "EUR") == NO_START_RATE

    state.execute("UPDATE portfolios SET base_currency = 'EUR' WHERE id = ?", [PF])
    _to_live(state)
    _snapshot(state, D1, 500.0, {"SPY.US": 2.0})
    _expect(state)
    assert BacktestReplay(lambda s: never, run).returns(state, PF, D1, D3) == NO_START_RATE

    rate(D1)
    _, curve, _ = run([never], [1.0], book, D1, D3, "EUR")
    assert curve == pytest.approx([660.0] * 3)
    lake.close()


def test_the_backtest_replay_says_why_it_cannot_run(state):
    _to_live(state)
    replay = BacktestReplay(lambda s: s, lambda *a: ([], []))
    assert replay.returns(state, PF, D1, D2) == NO_EXPECTATION
    _expect(state)
    assert "holdings" in replay.returns(state, PF, D1, D2)
    assert start_book(state, PF, D1) is None


def test_session_returns_skip_the_first_point():
    assert session_returns([D1, D2], [100.0, 110.0]) == {D2: pytest.approx(0.1)}


# ---- REQ-LEAD-GAP-5 ---------------------------------------------------------------


def test_the_expectation_holds_versions_range_drop_turnover_and_cost(state):
    exp = _expect(state)
    assert exp.strategies[0].version == 3
    assert (exp.yearly_return_low, exp.yearly_return_mid, exp.yearly_return_high) == (
        -0.10, 0.12, 0.30)  # fmt: skip
    assert (exp.worst_drop, exp.turnover_annual, exp.cost_annual) == (0.20, 4.0, 0.004)
    assert exp.missing == ()
    (stored,) = frozen_expectations(state, PF)
    assert stored.yearly_return_low == -0.10 and stored.strategies == exp.strategies


def test_nobody_can_change_the_frozen_expectation(state):
    _expect(state)
    with pytest.raises(sqlite3.DatabaseError, match="frozen"):
        state.execute("UPDATE live_expectations SET expectation_json = '{}'")
    with pytest.raises(sqlite3.DatabaseError, match="frozen"):
        state.execute("DELETE FROM live_expectations")


def test_a_figure_never_recorded_is_missing_not_zero():
    exp = build_expectation(
        PF, D1, [(ExpectedStrategy("old", 1.0, "auto"), [SurvivalReport("oos", True, {})])], {}
    )
    assert exp.yearly_return_low is None and exp.worst_drop is None
    assert {"low yearly return", "worst expected drop", "turnover", "cost"} <= set(exp.missing)


def test_weights_mix_the_range_and_the_deepest_drop_counts():
    a = [SurvivalReport("mc_trades", True, {"p05_return": -0.2, "p95_return": 0.4,
                                            "p95_max_dd": 0.3})]  # fmt: skip
    b = [SurvivalReport("mc_trades", True, {"p05_return": 0.0, "p95_return": 0.2,
                                            "p95_max_dd": 0.1})]  # fmt: skip
    exp = build_expectation(
        PF, D1,
        [(ExpectedStrategy("a", 1.0, "auto"), a), (ExpectedStrategy("b", 3.0, "auto"), b)],
        {},
    )  # fmt: skip
    assert exp.yearly_return_low == pytest.approx(-0.05)
    assert exp.worst_drop == 0.3


# ---- REQ-LEAD-GAP-6 ---------------------------------------------------------------


def test_events_come_together_with_date_and_reason(state):
    _to_live(state, D1)
    audit = AuditLog(state)
    at = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    audit.record("user:o", "live.allocation_set", "portfolio", PF, portfolio_id=PF,
                 details={"reason": "add 1,000"}, at=at)  # fmt: skip
    audit.record("user:o", "order.place", "order", "o1", portfolio_id=PF, at=at)
    audit.record("user:o", "subscription.mode", "subscription", "s1", portfolio_id=PF,
                 details={"from": "approve", "to": "auto"}, at=at)  # fmt: skip
    state.execute(
        "INSERT INTO portfolio_cash_flows (portfolio_id, flow_date, kind, amount, note,"
        " created_at, created_by) VALUES (?, '2026-12-16', 'deposit', 500, 'top up',"
        " '2026-12-16T09:00:00+00:00', 'user:o')",
        [PF],
    )
    state.execute(
        "INSERT INTO risk_halts (kind, scope, portfolio_id, halt, reason, tripped_by,"
        " tripped_at) VALUES ('kill', 'portfolio', ?, 'all', 'news day', 'user:o',"
        " '2026-12-16T15:00:00+00:00')",
        [PF],
    )
    events = record_events(state, PF, since=D1)
    kinds = [e.kind for e in events]
    assert kinds.count("stage") == 3
    assert {"amount", "manual_order", "strategy", "deposit", "halt"} <= set(kinds)
    by_kind = {e.kind: e for e in events}
    assert by_kind["amount"].reason == "add 1,000" and by_kind["amount"].day == D2
    assert by_kind["deposit"].reason == "top up" and by_kind["deposit"].day == D3
    assert by_kind["strategy"].reason == "follow set to auto"
    assert by_kind["halt"].reason == "news day"
    assert [e.at for e in events] == sorted(e.at for e in events)


def test_events_say_stages_and_strategies_in_everyday_words(state):
    _to_live(state, D1)
    AuditLog(state).record("system", "subscription.create", "subscription", "sub_1",
                           portfolio_id=PF, at=datetime(2026, 12, 15, 10, 0, tzinfo=UTC),
                           details={"strategy_id": "mom", "mode": "auto",
                                    "reason": "default_book"})  # fmt: skip
    events = record_events(state, PF, since=D1)
    stages = [e.reason for e in events if e.kind == "stage"]
    assert stages[-1] == "broker paper to small live: up"
    [follow] = [e for e in events if e.kind == "strategy"]
    assert follow.strategy_id == "mom" and follow.reason == "followed when it was approved"
    # the view names the strategy as people read it, never by its id
    [shown] = [e for e in build_record_view(state, PF).events if e.kind == "strategy"]
    assert shown.reason == "Mom: followed when it was approved"


def test_events_never_restart_or_shorten_the_record(state):
    _to_live(state, D1)
    for d in (D2, D3):
        _gate(state, d, live=0.01, model=0.01)
        record_days(state, d, replay=FakeReplay({d: 0.01}))
    AuditLog(state).record("user:o", "live.allocation_set", "portfolio", PF, portfolio_id=PF,
                           details={"reason": "more"})  # fmt: skip
    view = build_record_view(state, PF)
    assert view.first_day == D1 and view.sessions == 2
    assert any(e.kind == "amount" for e in view.events)


# ---- the view (REQ-LEAD-GAP-2 to -4) -------------------------------------------------


def test_the_view_draws_growth_of_one_with_the_tests_range_and_a_gap_sentence(state):
    _to_live(state, D1)
    _expect(state)
    _gate(state, D2, live=0.02, model=0.01)
    _gate(state, D3, live=None, model=0.01)
    replay = FakeReplay({D2: 0.01, D3: 0.01})
    for d in (D2, D3):
        record_days(state, d, replay=replay)
    view = build_record_view(state, PF, min_sessions=63)
    p2, p3 = view.points
    assert p2.live == pytest.approx(1.02) and p2.replay == pytest.approx(1.01)
    assert p3.live is None and p3.live_missing == NO_LIVE  # a gap, never zero
    assert p3.replay == pytest.approx(1.01 * 1.01)
    assert p2.test_low < 1.0 < p2.test_high
    # the gap compares the same dates: the last session both lines have
    assert view.gap_sentence == (
        "Over 1 session the portfolio returned +2.00% and the replayed test +1.00%:"
        " 1.00% ahead of it."
    )
    assert view.phrase == "too_early" and view.phrase_words == "Too early to tell"
    assert view.proof.words == "Not proof yet"
    assert view.expectation is not None and view.expectation.yearly_return_low == -0.10


def test_the_view_splits_each_months_gap_by_cause_newest_first(state):
    _to_live(state, D1)
    parts = dict.fromkeys(PARTS, 0.0)
    rows = [
        SessionSplit(day=D2, value=10_000.0, gap=-30.0, parts=parts | {"costs": -30.0}),
        SessionSplit(day=date(2027, 1, 4), value=10_000.0, gap=-60.0,
                     parts=parts | {"unexplained": -60.0}),
    ]  # fmt: skip
    store_gap_days(state, PF, rows)
    january, december = build_record_view(state, PF).gap_months
    assert (january.month, january.gap_bps, january.verdict) == ("2027-01", -60.0, "Not explained")
    assert (december.month, december.verdict) == ("2026-12", "Explained")
    assert [p.part for p in december.parts] == list(PARTS)
    assert {p.part: p.bps for p in december.parts}["costs"] == pytest.approx(-30.0)


def test_a_portfolio_that_never_traded_real_money_has_an_empty_record(state):
    view = build_record_view(state, PF)
    assert view.first_day is None and view.points == [] and view.events == []
    assert view.gap_sentence == "No real-money session is recorded yet." and view.money == "paper"


# ---- REQ-LEAD-GAP-2: a person who follows on paper ----------------------------------------------


def _follow(state, strategy_id="mom", mode="paper", weight=1.0, since=D1):
    at = f"{since.isoformat()}T08:00:00+00:00"
    state.execute(
        "INSERT OR IGNORE INTO strategies (id, status, class_path, params_json, created_at,"
        " updated_at) VALUES (?, 'active', 'x.Y', '{}', ?, ?)",
        [strategy_id, at, at],
    )
    [owner] = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [PF])
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, weight,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [f"sub_{strategy_id}", owner[0], strategy_id, PF, mode, weight, at, at],
    )


def _model(state, strategy_id, values):
    state.execute(
        "INSERT OR IGNORE INTO tick_runs (id, started_at, status) VALUES ('t', 'x', 'ok')"
    )
    for day, value in values.items():
        state.execute(
            "INSERT INTO shadow_portfolio_snapshots (tick_id, strategy_id, as_of, taken_at, cash,"
            " positions_json, total_value) VALUES ('t', ?, ?, 'x', 0, '{}', ?)",
            [strategy_id, day.isoformat(), value],
        )


def _rerun(state, strategy_id, points):
    state.execute(
        "INSERT INTO trial_reruns (strategy_id, version, on_trial_since, ran_at, through,"
        " points_json) VALUES (?, 'v', '2026-12-01', 'x', ?, ?)",
        [strategy_id, max(points).isoformat(),
         json.dumps([[d.isoformat(), v] for d, v in sorted(points.items())])],
    )  # fmt: skip


def test_a_paper_follower_sees_the_same_lines_marked_paper(state):
    _follow(state)
    for day, value in ((D1, 9_000.0), (D2, 9_100.0), (D3, 9_200.0)):
        _snapshot(state, day, value, {})  # its total is 1,000 more
    _model(state, "mom", {D1: 100.0, D2: 102.0, D3: 102.0})
    _rerun(state, "mom", {D1: 1.0, D2: 1.03})
    state.execute(
        "INSERT INTO survival_reports (strategy_id, test_id, passed, metrics_json, created_at)"
        " VALUES ('mom', 'mc_trades', 1, ?, 'x')",
        [json.dumps({"p05_return": -0.1, "p95_return": 0.3, "p95_max_dd": 0.2})],
    )
    view = build_record_view(state, PF)
    assert (view.money, view.first_day, view.sessions) == ("paper", D1, 2)
    first, second = view.points
    assert (first.live, first.model, first.replay) == pytest.approx((1.01, 1.02, 1.03))
    assert second.live == pytest.approx(1.02) and second.replay is None
    assert "weekly replay" in (second.replay_missing or "")
    assert first.test_low is not None and first.test_high is not None
    assert view.gap_sentence.startswith("Over 1 session the portfolio returned +1.00%")
    assert view.phrase == "too_early" and view.gap_months == []


def test_a_deposit_is_no_paper_result_and_a_part_of_the_book_is_not_the_book(state):
    _follow(state, "mom", weight=1.0)
    _follow(state, "slow", "approve", weight=3.0)
    _snapshot(state, D1, 9_000.0, {})
    _snapshot(state, D2, 14_000.0, {})
    state.execute(
        "INSERT INTO portfolio_cash_flows (portfolio_id, flow_date, kind, amount, created_at,"
        " created_by) VALUES (?, ?, 'deposit', 5000, 'x', 'x')",
        [PF, D2.isoformat()],
    )
    _model(state, "mom", {D1: 100.0, D2: 104.0})
    [point] = build_record_view(state, PF).points
    assert point.live == pytest.approx(1.0) and point.model is None
    _model(state, "slow", {D1: 100.0, D2: 100.0})
    [point] = build_record_view(state, PF).points
    assert point.model == pytest.approx(1.01)


def test_real_money_is_never_joined_to_the_paper_days_before_it(state):
    _follow(state)
    _snapshot(state, D1, 9_000.0, {})
    _snapshot(state, D2, 9_100.0, {})
    assert build_record_view(state, PF).money == "paper"
    _to_live(state, D3)
    view = build_record_view(state, PF)
    assert (view.money, view.first_day, view.points) == ("real_money", D3, [])


def test_alerts_alone_make_no_record(state):
    _follow(state, mode="notify")
    _snapshot(state, D1, 9_000.0, {})
    assert build_record_view(state, PF).first_day is None
