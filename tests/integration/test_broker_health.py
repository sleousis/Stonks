"""Broker gateway health (roadmap 19.4): status per gateway, one
high-urgency alert a day, auto paused after a long outage or a real fault,
a recovery note, the health checks and the Sunday re-login reminder."""

from __future__ import annotations

import socket
from datetime import UTC, datetime

import pytest

from stonks.core.clock import FakeClock
from stonks.execution.brokers.ibkr.settings import (
    IbkrBrokerConfig,
    IbkrEfficiencySettings,
    IbkrHealthSettings,
)
from stonks.production.broker_health import (
    GatewayTarget,
    ProbeResult,
    SocketProbe,
    check_gateways,
    check_order_efficiency,
    gateway_health_checks,
    gateway_statuses,
    gateway_targets,
    send_reauth_reminder,
)

MON = datetime(2026, 9, 28, 13, 0, tzinfo=UTC)
TUE = datetime(2026, 9, 29, 13, 0, tzinfo=UTC)
TARGET = GatewayTarget(
    name="paper", host="ib-gateway-paper", port=4004, mode="paper", portfolios=("pf_default",)
)
SETTINGS = IbkrHealthSettings(alert_after_failures=2, pause_after_sessions=2)


class FakeProbe:
    def __init__(self, *results: ProbeResult) -> None:
        self.results = list(results)

    def probe(self, target):
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


UP = ProbeResult(connected=True, detail="ok", latency_ms=3.0)
DOWN = ProbeResult(connected=False, detail="ConnectionRefusedError")


def _auto_subscription(state) -> str:
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES ('s1', 'x.Y', '{}', 'active', 'x', 'x')"
    )
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, weight,"
        " created_at, updated_at) SELECT 'sub_1', owner_id, 's1', id, 'auto', 1.0, 'x', 'x'"
        " FROM portfolios WHERE id = 'pf_default'"
    )
    return "sub_1"


def test_a_healthy_gateway_is_stored(state):
    sent: list = []
    (check,) = check_gateways(
        state, [TARGET], FakeProbe(UP), SETTINGS, clock=FakeClock(MON), publish=sent.append
    )
    assert check.status.connected and check.status.last_ok_at == check.status.last_check_at
    assert not sent
    (hc,) = gateway_health_checks(state)
    assert hc.name == "broker:paper" and hc.ok


def test_a_down_gateway_fails_health_but_never_opens_the_operational_halt(state, lake):
    from stonks.config import HealthConfig
    from stonks.production.halts import run_health

    check_gateways(
        state, [TARGET], FakeProbe(DOWN), SETTINGS, clock=FakeClock(MON), publish=lambda e: 0
    )
    report = run_health(state, lake, [], HealthConfig())
    broker = [c for c in report.checks if c.name == "broker:paper"]
    assert broker and not broker[0].ok
    kinds = [r["kind"] for r in state.sql("SELECT kind FROM risk_halts")]
    assert "operational" not in kinds


#: Both get the steps, and the owner's name the portfolio, so they lead to a
#: page of their own. Health is for admins.
OUTAGE = {
    "owner": "/help/runbooks?portfolio=pf_default#broker-outage",
    "admins": "/help/runbooks#broker-outage",
}
LOGIN = {
    "owner": "/help/runbooks?portfolio=pf_default#gateway-login",
    "admins": "/help/runbooks#gateway-login",
}
OWNER_AND_ADMINS = {"owner": "/profile/live/pf_default", "admins": "/health"}


def links(events) -> dict[str, str | None]:
    return {e.audience.kind: e.deep_link for e in events}


def test_repeated_failures_alert_once_a_day_then_recover(state):
    sent: list = []
    probe = FakeProbe(DOWN, DOWN, DOWN, UP)
    first = check_gateways(
        state, [TARGET], probe, SETTINGS, clock=FakeClock(MON), publish=sent.append
    )[0]
    assert not first.alerted and not sent
    second = check_gateways(
        state, [TARGET], probe, SETTINGS, clock=FakeClock(MON), publish=sent.append
    )[0]
    assert second.alerted
    assert {e.urgency for e in sent} == {"high"}
    assert len(sent) == 2  # the owner and the admins
    assert links(sent) == OUTAGE
    third = check_gateways(
        state, [TARGET], probe, SETTINGS, clock=FakeClock(MON), publish=sent.append
    )[0]
    assert not third.alerted and len(sent) == 2
    (hc,) = gateway_health_checks(state)
    assert not hc.ok and "3 failed checks" in hc.detail
    back = check_gateways(
        state, [TARGET], probe, SETTINGS, clock=FakeClock(MON), publish=sent.append
    )[0]
    assert back.recovered and back.status.alerted_at is None
    assert "back" in sent[-1].title
    assert links(sent[2:]) == OWNER_AND_ADMINS


def test_an_outage_over_two_sessions_pauses_auto(state, monkeypatch):
    monkeypatch.setattr("stonks.production.auto_pause._notify_owner", lambda *a: None)
    sub = _auto_subscription(state)
    probe = FakeProbe(DOWN, DOWN)
    monday = check_gateways(
        state, [TARGET], probe, SETTINGS, clock=FakeClock(MON), publish=lambda e: None
    )[0]
    assert monday.paused == ()
    tuesday = check_gateways(
        state, [TARGET], probe, SETTINGS, clock=FakeClock(TUE), publish=lambda e: None
    )[0]
    assert tuesday.paused == (sub,)
    reason = state.sql("SELECT paused_reason FROM subscriptions WHERE id = ?", [sub])[0][0]
    assert reason.startswith("broker_error: gateway paper")


def test_a_real_fault_pauses_at_once(state, monkeypatch):
    monkeypatch.setattr("stonks.production.auto_pause._notify_owner", lambda *a: None)
    sub = _auto_subscription(state)
    fault = ProbeResult(connected=False, detail="account U1 is not DU", fault="wrong_account")
    (check,) = check_gateways(
        state, [TARGET], FakeProbe(fault), SETTINGS, clock=FakeClock(MON), publish=lambda e: None
    )
    assert check.paused == (sub,)
    assert gateway_statuses(state)[0].fault == "wrong_account"


def test_a_probe_that_raises_counts_as_down(state):
    (check,) = check_gateways(
        state,
        [TARGET],
        FakeProbe(RuntimeError("boom")),
        SETTINGS,
        clock=FakeClock(MON),
        publish=lambda e: 0,
    )
    assert not check.status.connected and "boom" in (check.status.detail or "")


def test_socket_probe_against_a_loopback_listener():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        up = SocketProbe(1.0).probe(GatewayTarget("x", "127.0.0.1", port, "paper"))
        assert up.connected and up.latency_ms is not None
    finally:
        server.close()
    down = SocketProbe(0.5).probe(GatewayTarget("x", "127.0.0.1", port, "paper"))
    assert not down.connected


def test_the_reminder_goes_once_per_audience_and_week(state):
    sent: list = []
    targets = [TARGET, GatewayTarget("live", "ib-gateway-live", 4003, "live")]
    assert send_reauth_reminder(state, targets, clock=FakeClock(MON), publish=sent.append) == 2
    keys = {e.dedupe_key for e in sent}
    assert keys == {"ibkr_reauth:2026-W40:pf:pf_default", "ibkr_reauth:2026-W40:admins"}
    assert all(e.urgency == "normal" for e in sent)
    assert links(sent) == LOGIN


def test_targets_from_config_and_secrets_refused():
    config = IbkrBrokerConfig.model_validate(
        {
            "gateways": {
                "paper": {"host": "h", "port": 4004, "mode": "paper", "portfolios": ["pf_a"]},
                "live": {"host": "h2", "port": 4003, "mode": "live", "account_id": "U123"},
            }
        }
    )
    names = [t.name for t in gateway_targets(config)]
    assert names == ["live", "paper"]
    with pytest.raises(ValueError, match="secret"):
        IbkrBrokerConfig.model_validate({"password": "hunter2"})
    with pytest.raises(ValueError, match="DU"):
        IbkrBrokerConfig.model_validate(
            {"gateways": {"p": {"host": "h", "port": 1, "mode": "paper", "account_id": "U1"}}}
        )
    with pytest.raises(ValueError, match="listed on gateways"):
        IbkrBrokerConfig.model_validate(
            {
                "gateways": {
                    "a": {"host": "h", "port": 1, "mode": "paper", "portfolios": ["pf"]},
                    "b": {"host": "h", "port": 2, "mode": "live", "portfolios": ["pf"]},
                }
            }
        )


# ---- IBKR's Order Efficiency Ratio (REQ-EXEC-BRK-16) ---------------------------------


def _messages(state, kind: str, n: int) -> None:
    for i in range(n):
        state.execute(
            "INSERT INTO broker_order_messages (gateway, account, day, kind, ref, created_at)"
            " VALUES ('paper', 'DUx1', '2026-09-28', ?, ?, 'x')",
            [kind, f"{kind}{i}"],
        )


def test_the_owner_hears_before_the_order_ratio_reaches_the_limit(state):
    sent: list = []

    def check(clock=MON):
        return check_order_efficiency(
            state,
            [TARGET],
            IbkrEfficiencySettings(min_messages=20),
            clock=FakeClock(clock),
            publish=sent.append,
        )

    _messages(state, "submitted", 19)
    assert check() == [] and sent == []
    _messages(state, "cancelled", 1)  # 20 messages, one order filled: 10
    _messages(state, "executed", 1)
    assert check() == [] and sent == []
    state.execute("DELETE FROM broker_order_messages WHERE kind = 'executed'")
    assert check() == ["paper"]  # 20: at the limit, not past it
    [near] = sent
    assert near.audience.portfolio_id == "pf_default"
    assert (near.category, near.urgency) == ("risk", "normal")
    assert near.deep_link == "/orders"
    assert "20.0" in near.body and "20 excessive" in near.body
    _messages(state, "submitted", 1)
    check()
    assert sent[1].dedupe_key != near.dedupe_key  # passing it alerts again
    assert sent[1].title == "Too many orders for the fills"
    assert check(TUE) == []  # a new day starts at zero


def test_the_order_ratio_alert_goes_out_once_a_day(state, monkeypatch):
    monkeypatch.setattr("stonks.notify.router._app_settings", lambda: None)
    _messages(state, "submitted", 18)
    settings = IbkrEfficiencySettings(min_messages=10)
    for _ in range(2):
        check_order_efficiency(state, [TARGET], settings, clock=FakeClock(MON))
    rows = state.sql("SELECT title FROM notification_outbox WHERE category = 'risk'")
    assert len(rows) == 1 and "order limit" in rows[0]["title"]
