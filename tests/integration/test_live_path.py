"""The path to real money of one portfolio (REQ-UX-MONEY-13,
REQ-EXEC-STAGE-12): every gate left between paper and live, in order, each
with its state and the one action that clears it."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from pathlib import Path

from stonks.core.clock import FixedClock
from stonks.production.live.gates import GateCheck, GateFacts, gate_report
from stonks.production.live.path import PATH_KEYS, real_money_path
from stonks.production.live.replay import NO_PRICES, NO_STRATEGY
from stonks.production.live.settings import StageGateSettings
from stonks.production.live.stages import change_stage
from tests.paper_seed import seed_paper_days

ROOT = Path(__file__).resolve().parents[2]
PF = "pf_default"
TODAY = date(2026, 9, 28)
WHEN = FixedClock(datetime(2026, 9, 1, 12, 0, tzinfo=UTC))
SETTINGS = StageGateSettings()
REPLAY_OK = GateCheck("recent_replay", True, "the replay decided every session")


def _follow(state, *, days=20, status="active", sid="s1"):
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


def _path(state, facts=None, blockers=()):
    facts = facts or GateFacts(extra_checks=(REPLAY_OK,))
    report = gate_report(state, PF, facts=facts, settings=SETTINGS, clock=FixedClock(
        datetime(2026, 9, 28, 22, 0, tzinfo=UTC)))  # fmt: skip
    return real_money_path(
        state,
        PF,
        report=report,
        facts=facts,
        account_blockers=list(blockers),
        settings=SETTINGS,
        today=TODAY,
    )


def _untranslated(path) -> list[str]:
    """Fixed sentences of the path with no Greek (the console shows them as
    they are; one with a name, a number or a command is put together there)."""
    greek = json.loads((ROOT / "web/src/app/core/i18n/el.json").read_text(encoding="utf-8"))
    # The clean replay in these tests is a stand-in: the real one has counts.
    said = [i.detail for i in path.items if i.key != "recent_replay"] + [
        i.action for i in path.items if i.action and i.place != "admin"
    ]
    return [s for s in said if not re.search(r"[\d:]", s) and s not in greek]


def _by_key(path):
    return {i.key: i for i in path.items}


def test_the_items_come_in_the_order_a_person_clears_them(state):
    path = _path(state)
    assert [i.key for i in path.items] == list(PATH_KEYS)
    assert _untranslated(path) == []
    assert PATH_KEYS[:5] == ("paper_days", "recent_replay", "go_live", "broker", "account_checks")
    assert PATH_KEYS[-1] == "stage_live_small"


def test_a_new_portfolio_starts_with_following_on_paper(state):
    path = _path(state)
    items = _by_key(path)
    assert items["paper_days"].state == "todo"
    assert items["paper_days"].place == "strategies"
    assert path.next_key == "paper_days"
    assert not path.ready
    # each later stage waits for the one before it
    assert items["stage_broker_paper"].state == "later"
    assert items["stage_live_small"].state == "later"


def test_paper_days_read_n_of_the_gate(state):
    _follow(state, days=7)
    item = _by_key(_path(state))["paper_days"]
    assert (item.state, item.value, item.required) == ("todo", 7, 20)
    assert "7 of 20" in item.detail
    assert item.action


def test_finished_paper_days_and_an_active_strategy_are_done(state):
    _follow(state, days=20)
    items = _by_key(_path(state, GateFacts(broker_linked=True, extra_checks=(REPLAY_OK,))))
    assert items["paper_days"].state == "done"
    assert items["go_live"].state == "done"
    assert items["recent_replay"].state == "done"
    assert items["broker"].state == "done"
    assert items["stage_gateway_readonly"].state == "todo"
    assert "Every check passes" in items["stage_gateway_readonly"].detail


def test_a_strategy_not_promoted_names_itself(state):
    _follow(state, status="shadow", sid="mom")
    item = _by_key(_path(state))["go_live"]
    assert item.state == "todo" and "mom" in item.detail


def test_account_checks_list_what_the_owner_clears_alone(state):
    items = _by_key(_path(state, blockers=["verify your email address"]))
    assert items["account_checks"].state == "todo"
    assert "verify your email address" in items["account_checks"].detail
    assert items["account_checks"].place == "profile"
    assert _by_key(_path(state))["account_checks"].state == "done"


def test_a_failed_replay_blocks_its_item(state):
    bad = GateCheck("recent_replay", False, "no decision in 5 sessions")
    item = _by_key(_path(state, GateFacts(extra_checks=(bad,))))["recent_replay"]
    assert item.state == "todo" and "no decision" in item.detail


def test_nothing_to_replay_is_not_done(state):
    """U-15: a replay of nothing read as Done next to "nothing to replay"."""
    for detail, state_, place in (
        (NO_STRATEGY, "todo", "strategies"),
        (NO_PRICES, "waiting", "admin"),
    ):
        none = GateCheck("recent_replay", None, detail)
        path = _path(state, GateFacts(extra_checks=(none,)))
        item = _by_key(path)["recent_replay"]
        assert (item.state, item.place) == (state_, place)
        assert item.action and "unavailable" not in item.detail
        assert not path.ready
    # a replay that is switched off asks for nothing
    off = GateCheck("recent_replay", None, "the replay is off")
    item = _by_key(_path(state, GateFacts(extra_checks=(off,))))["recent_replay"]
    assert item.state == "done"


def test_broker_paper_shows_its_sessions_drill_and_allocation(state):
    for s in ("gateway_readonly", "broker_paper"):
        change_stage(
            state, PF, s, actor="u", reason="r", gate_report={"target": s, "passed": True},
            clock=WHEN,
        )  # fmt: skip
    items = _by_key(_path(state))
    assert items["stage_gateway_readonly"].state == "done"
    assert items["stage_broker_paper"].state == "done"
    assert items["broker_paper_sessions"].state == "todo"
    assert items["broker_paper_sessions"].required == SETTINGS.min_broker_paper_sessions
    assert items["kill_switch_drill"].state == "waiting"
    # Plain words: the command is the admin's, in the action (U-15).
    assert items["kill_switch_drill"].detail == "No passing Stop trading drill yet."
    # REQ-EXEC-STAGE-7, REQ-EXEC-DOWN-8: the rehearsals wait for the person at the PC
    assert items["rehearsals"].state == "waiting" and items["rehearsals"].place == "admin"
    assert "weekly re-authentication" in items["rehearsals"].detail
    assert "time-off drill" in items["rehearsals"].detail
    assert (items["rehearsals"].value, items["rehearsals"].required) == (0, 5)
    assert items["allocation"].state == "todo"
    assert items["stage_live_small"].state == "todo"
    assert "Still needed" in items["stage_live_small"].detail


def test_a_real_money_book_is_ready(state):
    for s in ("gateway_readonly", "broker_paper", "live_small"):
        change_stage(
            state, PF, s, actor="u", reason="r", gate_report={"target": s, "passed": True},
            clock=WHEN,
        )  # fmt: skip
    _follow(state)
    facts = GateFacts(broker_linked=True, allocation_set=True, extra_checks=(REPLAY_OK,))
    path = _path(state, facts)
    items = _by_key(path)
    assert items["stage_live_small"].state == "done"
    assert items["broker_paper_sessions"].state == "done"
    assert items["kill_switch_drill"].state == "done"
    assert items["kill_switch_drill"].detail == "Passed at the gate into real money."
    assert items["rehearsals"].state == "done"
    assert path.ready and path.next_key is None
    assert _untranslated(path) == []


def test_an_exchange_with_no_test_account_shows_the_practice_stage(state):
    """REQ-LEAD-COIN-18: the same step, in its own words."""
    from stonks.production.live.practice import BrokerRoute

    facts = GateFacts(
        broker_linked=True,
        extra_checks=(REPLAY_OK,),
        route=BrokerRoute("Kraken", False, ("market", "limit"), "EUR"),
    )
    items = _by_key(_path(state, facts))
    assert tuple(items) == PATH_KEYS
    assert items["stage_broker_paper"].title == "Practice stage"
    assert items["stage_live_small"].detail == "Comes after: Practice stage."
    for t in ("gateway_readonly", "exchange_practice"):
        change_stage(state, PF, t, actor="u", reason="r", test_account=False, clock=WHEN,
                     gate_report={"target": t, "passed": True})  # fmt: skip
    path = _path(state, facts)
    items = _by_key(path)
    assert items["stage_broker_paper"].state == "done"
    assert items["broker_paper_sessions"].detail == "Practice sessions: 0 of 20."
    assert items["rehearsals"].detail.startswith("Still to rehearse at the practice stage:")
    assert path.next_key != "stage_broker_paper"
