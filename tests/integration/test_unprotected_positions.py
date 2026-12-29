"""Which positions have no confirmed stop at the broker and why
(REQ-EXEC-DOWN-3), and the one alert per filled entry that still has none
after an hour (REQ-EXEC-DOWN-4)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from stonks.execution.brokers.base import StopSupport
from stonks.production.live.settings import StopAlertSettings
from stonks.production.live.stop_choice import (
    accept_stop_risk,
    stop_risk_acceptance,
    stop_settings_for,
    turn_stops_on,
)
from stonks.production.live.unprotected import alert_missing_stops, unprotected_positions
from stonks.production.risk import RiskPolicy
from stonks.production.rules._stop_settings import ProtectiveStopSettings

PF = "pf_default"


def no_lake(_tickers):
    return None


FILLED = datetime(2026, 3, 17, 14, 30, tzinfo=UTC)
NOW = FILLED + timedelta(minutes=61)
ENTRY = "2026-03-16:pf_default:s1:AAPL.US:buy"


def order(state, cid, *, ticker="AAPL.US", side="buy", qty=10.0, state_="filled", origin="strategy",
          stop_of=None, context=None, at=FILLED, reason=None):  # fmt: skip
    context = {"entry_client_id": stop_of} if stop_of else (context or {})
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
        " status_reason, portfolio_id, strategy_id, origin, protective, time_in_force,"
        " stop_price, decision_context_json, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 's1', ?, ?, 'gtc', ?, ?, ?, ?)",
        [cid, ticker, side, qty, "stop" if stop_of else "market",
         state_ if state_ in ("filled", "cancelled", "rejected") else "pending", state_, reason,
         PF, origin, int(bool(stop_of)), 180.0 if stop_of else None, json.dumps(context),
         at.isoformat(), at.isoformat()],
    )  # fmt: skip


def fill(state, cid, *, ticker="AAPL.US", qty=10.0, at=FILLED):
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES (?, ?, ?, 200, 0, ?, ?)",
        [cid, ticker, qty, at.isoformat(), PF],
    )


@pytest.fixture
def held(state):
    """10 shares a strategy bought, filled an hour ago."""
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, artifact_path, status, created_at,"
        " updated_at) VALUES ('s1', 'x.Y', '{}', 'a', 'active', 'x', 'x')"
    )
    order(state, ENTRY)
    fill(state, ENTRY)
    return state


def found(state, *, on=True, outside=None, support=None):
    return unprotected_positions(
        state, PF, settings_for=lambda sid: ProtectiveStopSettings(enabled=on), on=NOW.date(),
        outside=outside, actions=None, support=support,
    )  # fmt: skip


NO_STOPS = StopSupport("eToro", holds=False, why_not="it takes market orders only")
HOLDS = StopSupport("Interactive Brokers", holds=True)


def test_a_confirmed_stop_for_all_of_it_is_protected(held):
    order(held, "st", side="sell", state_="accepted", stop_of=ENTRY)
    assert found(held) == []


@pytest.mark.parametrize(
    ("stop_state", "on", "reason"),
    [
        (None, False, "stops_off"),
        (None, True, "not_placed"),
        ("submitted", True, "unconfirmed"),
        ("rejected", True, "refused"),
        ("cancelled", True, "ended"),
        ("expired", True, "ended"),
    ],
)
def test_the_reason_it_has_none(held, stop_state, on, reason):
    if stop_state:
        order(held, "st", side="sell", state_=stop_state, stop_of=ENTRY, reason="price too far")
    [p] = found(held, on=on)
    assert (p.ticker, p.holder, p.quantity, p.covered, p.reason) == (
        "AAPL.US", "strategy", 10.0, 0.0, reason)  # fmt: skip
    assert p.detail == ("price too far" if reason == "refused" else None)
    assert p.stops_on is on and p.since == FILLED


def test_a_broker_that_holds_no_stop_is_the_reason(held):
    """REQ-EXEC-DOWN-10: "the next check places it" is never true at eToro,
    and an order it refused before does not hide why."""
    [p] = found(held, support=NO_STOPS)
    assert p.reason == "broker_cannot" and p.detail == NO_STOPS.sentence
    order(held, "st", side="sell", state_="rejected", stop_of=ENTRY, reason="not (stop)")
    assert found(held, support=NO_STOPS)[0].reason == "broker_cannot"
    assert found(held, on=False, support=NO_STOPS)[0].reason == "stops_off"
    assert found(held, support=HOLDS)[0].reason == "refused"


def test_a_stop_for_part_of_it_leaves_the_rest(held):
    order(held, "st", side="sell", qty=4.0, state_="accepted", stop_of=ENTRY)
    [p] = found(held)
    assert (p.reason, p.covered, p.uncovered) == ("partial", 4.0, 6.0)


def test_a_stop_on_the_wrong_side_covers_nothing(held):
    order(held, "st", side="buy", state_="accepted", stop_of=ENTRY)
    [p] = found(held)
    assert p.covered == 0.0


def test_a_halt_of_all_orders_pauses_the_stop(held):
    from stonks.production.halts import trip_halt

    trip_halt(held, "kill", reason="drill", actor="t", portfolio_id=PF, scope="portfolio",
              halt="all")  # fmt: skip
    [p] = found(held)
    assert p.reason == "paused"


def test_positions_bought_by_hand_and_outside_have_their_own_line(held):
    order(held, "m1", ticker="MSFT.US", origin="manual")
    fill(held, "m1", ticker="MSFT.US")
    order(held, "m2", ticker="NVDA.US", origin="manual", context={"stop_price": 90})
    fill(held, "m2", ticker="NVDA.US")
    rows = {p.ticker: (p.holder, p.reason, p.stops_on)
            for p in found(held, on=False, outside={"GOLD.US": 3.0})}  # fmt: skip
    assert rows == {
        "AAPL.US": ("strategy", "stops_off", False),
        "GOLD.US": ("outside", "outside", False),
        "MSFT.US": ("by_hand", "no_stop_asked", False),
        "NVDA.US": ("by_hand", "not_placed", True),
    }


def alert(state, *, now=NOW, on=True, minutes=60, events=None, support=None):
    events = [] if events is None else events
    risk = RiskPolicy.model_validate({"rules": {"protective_stops": {"enabled": on}}})
    out = alert_missing_stops(state, risk, [PF], now=now, actions_for=no_lake, publish=events.append,
                              settings=StopAlertSettings(after_minutes=minutes),
                              support_for=lambda pid: support)  # fmt: skip
    return out, events


def test_an_entry_with_no_stop_after_an_hour_alerts_its_owner(held):
    early, none = alert(held, now=FILLED + timedelta(minutes=59))
    assert early.late == () and none == []
    out, [event] = alert(held)
    assert [p.ticker for p in out.late] == ["AAPL.US"]
    assert (event.urgency, event.category, event.live) == ("high", "risk", True)
    assert "AAPL.US" in event.body and event.deep_link == "/portfolios"
    assert event.audience.kind == "owner" and event.portfolio_id == PF


def test_the_alert_is_one_per_entry_until_a_later_stop_ends_too(held):
    _, [first] = alert(held)
    _, [again] = alert(held, now=NOW + timedelta(hours=30))
    assert first.dedupe_key == again.dedupe_key
    order(held, "st", side="sell", state_="accepted", stop_of=ENTRY)
    assert alert(held)[1] == []
    ended = NOW + timedelta(hours=2)
    held.execute("UPDATE orders SET state = 'cancelled', status = 'cancelled', updated_at = ?"
                 " WHERE client_id = 'st'", [ended.isoformat()])  # fmt: skip
    assert alert(held, now=ended + timedelta(minutes=30))[1] == []
    _, [second] = alert(held, now=ended + timedelta(minutes=61))
    assert second.dedupe_key != first.dedupe_key


def test_no_alert_with_stops_off_or_the_alert_off(held):
    assert alert(held, on=False)[1] == []
    out = alert_missing_stops(held, RiskPolicy(), [PF], now=NOW, actions_for=no_lake,
                              settings=StopAlertSettings(enabled=False))  # fmt: skip
    assert out.portfolios == 0


def test_at_a_broker_that_holds_no_stop_the_owner_is_told_until_they_accept(held):
    """REQ-EXEC-DOWN-10: the alert says why, and stops once the owner wrote
    that positions there have none. At IBKR an old word hides nothing."""
    from stonks.accounts.scope import Scope

    out, [event] = alert(held, support=NO_STOPS)
    assert [p.reason for p in out.late] == ["broker_cannot"]
    assert "Stonks cannot place a protective stop at eToro" in event.body
    accept_stop_risk(held, Scope.service("t"), PF)
    out, events = alert(held, support=NO_STOPS)
    assert events == [] and out.late == () and out.portfolios == 1
    assert len(alert(held, support=HOLDS)[1]) == 1


def test_one_unreadable_portfolio_never_stops_the_rest(held):
    risk = RiskPolicy.model_validate({"rules": {"protective_stops": {"enabled": True}}})
    events = []
    out = alert_missing_stops(
        held, risk, ["pf_gone", PF], now=NOW, actions_for=no_lake, publish=events.append
    )
    assert out.failed == ("pf_gone",) and len(events) == 1


def test_the_choice_changes_only_the_portfolios_own_stops(state):
    from stonks.accounts.portfolios import PortfolioRepository
    from stonks.accounts.scope import Scope

    scope, repo = Scope.service("t"), PortfolioRepository(state)
    repo.set_risk_policy(scope, PF, {"max_positions": 5} if "max_positions" in
                         RiskPolicy.model_fields else {}, reason="t")  # fmt: skip
    before = dict(repo.get(scope, PF).risk_policy)
    assert stop_risk_acceptance(state, PF) is None
    accept_stop_risk(state, scope, PF)
    taken = stop_risk_acceptance(state, PF)
    assert taken is not None and "no stop at the broker" in taken.statement
    assert not stop_settings_for(state, RiskPolicy(), PF)(None).enabled
    turn_stops_on(state, scope, PF)
    assert stop_risk_acceptance(state, PF) is None
    assert stop_settings_for(state, RiskPolicy(), PF)(None).enabled
    after = dict(repo.get(scope, PF).risk_policy)
    # nothing but the switch is stored: a stored default would be a limit
    assert after.pop("rules") == {"protective_stops": {"enabled": True}}
    before.pop("rules", None)
    assert after == before
    accept_stop_risk(state, scope, PF)
    assert not stop_settings_for(state, RiskPolicy(), PF)(None).enabled
