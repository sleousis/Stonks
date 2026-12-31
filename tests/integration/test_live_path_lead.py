"""The path to real money, beyond the gates (REQ-LEAD-START-1 to -3):
the earliest dates, the steps Stonks cannot see, and the gate into broker
paper that fails while a strategy can choose a fund the account may not buy."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime

import pytest

from stonks.accounts.rules import AccountProfile, AccountRuleInputs, InstrumentFacts
from stonks.accounts.rules.buyable import strategy_choices, unbuyable
from stonks.core.clock import FixedClock
from stonks.production.live.gates import GateCheck, GateFacts, buyable_check, gate_report
from stonks.production.live.owner_steps import (
    OWNER_STEPS,
    UnknownStepError,
    owner_steps,
    tick_step,
)
from stonks.production.live.path import real_money_path
from stonks.production.live.path_dates import PathTimeline, StrategyPaper
from stonks.production.live.settings import StageGateSettings
from stonks.scheduling.calendar import get_calendar
from tests.paper_seed import seed_paper_days

PF = "pf_default"
TODAY = date(2026, 12, 18)
SETTINGS = StageGateSettings()
REPLAY_OK = GateCheck("recent_replay", True, "the replay decided every session")
EU_RETAIL = AccountProfile(portfolio_id=PF, jurisdiction="eu", base_currency="EUR")


def _follow(state, *, days=20, status="shadow", sid="mom"):
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES (?, 'x.Y', '{}', ?, 'x', 'x')",
        [sid, status],
    )
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, weight,"
        " created_at, updated_at) SELECT ?, owner_id, ?, id, 'paper',"
        " 1.0, 'x', 'x' FROM portfolios WHERE id = ?",
        [f"sub_{sid}", sid, PF],
    )
    seed_paper_days(state, f"sub_{sid}", days, PF)


def _path(state, *, timeline=None, steps=()):
    facts = GateFacts(extra_checks=(REPLAY_OK,))
    report = gate_report(
        state, PF, facts=facts, settings=SETTINGS,
        clock=FixedClock(datetime(2026, 12, 18, 22, 0, tzinfo=UTC)),
    )  # fmt: skip
    return real_money_path(
        state,
        PF,
        report=report,
        facts=facts,
        account_blockers=[],
        settings=SETTINGS,
        today=TODAY,
        timeline=timeline,
        owner_steps=steps,
    )


# ---- REQ-LEAD-START-1 ---------------------------------------------------------------


def test_each_gate_not_passed_has_its_earliest_date(state):
    _follow(state, days=20)
    timeline = PathTimeline(
        strategies=(StrategyPaper("mom", days=100, need=173, active=False),),
        calendar=get_calendar("XNYS"),
    )
    path = _path(state, timeline=timeline)
    items = {i.key: i for i in path.items}
    assert items["paper_days"].due is None  # done: 20 of 20
    assert items["go_live"].due is not None
    assert "100 of 173 paper days" in items["go_live"].detail
    assert items["go_live"].required == 173
    assert items["stage_gateway_readonly"].due == items["go_live"].due
    assert items["stage_live_small"].due > items["stage_broker_paper"].due
    assert path.first_real_order > items["stage_live_small"].due
    assert path.first_real_order_sessions == 73 + 5 + 20 + 1


def test_without_a_timeline_the_path_has_no_dates(state):
    path = _path(state)
    assert path.first_real_order is None
    assert all(i.due is None for i in path.items)


# ---- REQ-LEAD-START-2 ---------------------------------------------------------------


def test_the_steps_stonks_cannot_see_start_unticked(state):
    steps = owner_steps(state, PF)
    assert [s.key for s in steps] == [s.key for s in OWNER_STEPS]
    assert {"account_funded", "second_username", "phone_approval", "market_data",
            "trading_permissions", "order_limits"} == {s.key for s in steps}  # fmt: skip
    assert all(not s.done and s.at is None and s.guide for s in steps)


def test_a_tick_is_stored_with_its_date_and_never_changed(state):
    when = FixedClock(datetime(2026, 12, 18, 9, 30, tzinfo=UTC))
    tick_step(state, PF, "market_data", done=True, actor="user:owner", clock=when)
    step = next(s for s in owner_steps(state, PF) if s.key == "market_data")
    assert step.done and step.at == datetime(2026, 12, 18, 9, 30, tzinfo=UTC)
    later = FixedClock(datetime(2026, 12, 19, 9, 0, tzinfo=UTC))
    tick_step(state, PF, "market_data", done=False, actor="user:owner", clock=later)
    step = next(s for s in owner_steps(state, PF) if s.key == "market_data")
    assert not step.done
    rows = state.sql("SELECT done FROM live_path_steps WHERE portfolio_id = ? ORDER BY id", [PF])
    assert [r["done"] for r in rows] == [1, 0]
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        state.execute("UPDATE live_path_steps SET done = 1")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        state.execute("DELETE FROM live_path_steps")


def test_an_unknown_step_is_refused(state):
    with pytest.raises(UnknownStepError):
        tick_step(state, PF, "moon_landing", done=True, actor="user:owner")


def test_the_path_carries_the_steps(state):
    tick_step(state, PF, "account_funded", done=True, actor="user:owner")
    path = _path(state, steps=owner_steps(state, PF))
    assert path.owner_steps[0].key == "account_funded" and path.owner_steps[0].done
    # a tick is the owner's word: it opens no gate
    assert path.next_key == "paper_days"


# ---- REQ-LEAD-START-3 ---------------------------------------------------------------

FACTS = {
    "SPY.US": InstrumentFacts(security_type="etf", isin="US78462F1030", currency="USD"),
    "QQQ.US": InstrumentFacts(security_type="etf", isin="US46090E1038", currency="USD"),
    "SXR8.XETRA": InstrumentFacts(security_type="etf", isin="IE00B5BMR087", currency="EUR"),
    "AAPL.US": InstrumentFacts(security_type="common_stock", isin="US0378331005", currency="USD"),
}


def _inputs(profile=EU_RETAIL, kid=None, restricted=None):
    return AccountRuleInputs(
        profile=profile,
        as_of=TODAY,
        instruments=FACTS,
        kid_available=kid or {},
        restricted=restricted or {},
    )


def test_an_eu_retail_account_may_not_buy_us_funds():
    found = unbuyable(_inputs(), FACTS)
    assert [(u.ticker, u.rule) for u in found] == [
        ("QQQ.US", "priips_kid"),
        ("SPY.US", "priips_kid"),
    ]
    assert "key information document" in found[0].reason


def test_a_document_flag_a_professional_or_a_us_account_buys_them():
    assert [u.ticker for u in unbuyable(_inputs(kid={"SPY.US": True}), FACTS)] == ["QQQ.US"]
    pro = AccountProfile(portfolio_id=PF, jurisdiction="eu", client_class="professional")
    assert unbuyable(_inputs(profile=pro), FACTS) == []
    assert (
        unbuyable(_inputs(profile=AccountProfile(portfolio_id=PF, jurisdiction="us")), FACTS) == []
    )


def test_the_restricted_list_counts_too():
    found = unbuyable(_inputs(restricted={"AAPL.US": "employer stock"}), ["AAPL.US"])
    assert [(u.ticker, u.rule) for u in found] == [("AAPL.US", "restricted")]


def test_a_strategy_chooses_its_named_tickers_else_the_universe():
    assert strategy_choices({"ticker": "SPY.US"}, ["A", "B"]) == ["SPY.US"]
    assert strategy_choices({"tickers": ["A", "C"]}, ["A", "B"]) == ["A", "C"]
    assert strategy_choices({}, ["A", "B"]) == ["A", "B"]


def test_the_gate_fails_and_names_each_instrument_and_strategy():
    inputs = _inputs()
    check = buyable_check(
        {
            "momentum": unbuyable(inputs, ["SPY.US", "QQQ.US", "SXR8.XETRA"]),
            "hold": unbuyable(inputs, ["SPY.US"]),
        }
    )
    assert check.passed is False
    assert check.value == ["QQQ.US", "SPY.US"]
    assert "SPY.US (hold, momentum)" in check.detail
    assert "QQQ.US (momentum)" in check.detail
    assert "2 instruments" in check.detail


def test_the_gate_passes_when_every_choice_is_buyable():
    check = buyable_check({"momentum": unbuyable(_inputs(), ["SXR8.XETRA", "AAPL.US"])})
    assert check.passed is True
    assert buyable_check(None).passed is None
