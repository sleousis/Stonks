"""The ``live_reconcile`` scheduler action and :func:`run_gateway_checks`
(roadmap 19.5): every portfolio listed on a gateway, through
``FakeIbGateway``. No network."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from stonks.config import Settings
from stonks.core.clock import FakeClock
from stonks.execution.brokers.ibkr.settings import IbkrBrokerConfig
from stonks.production.live.checks import list_reports, run_gateway_checks
from stonks.scheduling.api_backend import API_ACTIONS
from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
from stonks.scheduling.jobs import JobSpec, RunContext
from stonks.scheduling.local import LOCAL_ACTIONS
from stonks.scheduling.triggers import Fire, SessionTrigger
from stonks.store.state import SqliteState
from tests.fakes.ib_gateway import AAPL, T0, FakeIbGateway


def _settings(tmp_path, gateways=None) -> Settings:
    s = Settings(
        state={"path": tmp_path / "state.sqlite"},
        notify={"backends": []},
        brokers={"ibkr": {"gateways": gateways or {}}},
    )
    with SqliteState(s.state.path) as state:
        state.migrate()
    return s


def _ctx(settings, kind="sod") -> RunContext:
    return RunContext(
        spec=JobSpec(
            f"live_{kind}_check",
            "live_reconcile",
            SessionTrigger("XNYS", "open", timedelta(minutes=-60)),
            params={"kind": kind},
        ),
        fire=Fire(T0, date(2026, 9, 28), "k"),
        run_id="srun_t",
        now=T0,
        settings=settings,
        notifier=None,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("registry", [LOCAL_ACTIONS, API_ACTIONS, IN_PROCESS_ACTIONS])
def test_the_job_skips_without_live_portfolios(tmp_path, registry):
    out = registry.get("live_reconcile")(_ctx(_settings(tmp_path)))
    assert out.status == "skipped" and out.detail["reason"] == "no_gateways"


def test_a_gateway_without_portfolios_is_skipped_too(tmp_path):
    gw = {"paper": {"host": "h", "port": 4004, "mode": "paper"}}
    out = LOCAL_ACTIONS.get("live_reconcile")(_ctx(_settings(tmp_path, gw)))
    assert out.status == "skipped"


def test_an_unreachable_gateway_fails_the_job_with_an_outage_report(tmp_path):
    import socket

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()  # nothing listens there
    gw = {
        "paper": {"host": "127.0.0.1", "port": port, "mode": "paper", "portfolios": ["pf_default"]}
    }
    settings = _settings(tmp_path, gw)
    settings.brokers.ibkr.connect_timeout_seconds = 0.5
    settings.brokers.ibkr.reconnect_deadline_seconds = 0.1
    out = LOCAL_ACTIONS.get("live_reconcile")(_ctx(settings))
    assert out.status == "failed" and out.alerted
    assert out.detail["statuses"] == {"pf_default": "outage"}
    with SqliteState(settings.state.path) as state:
        [report] = list_reports(state)
    assert report.kind == "sod" and report.status == "outage"


def test_run_gateway_checks_uses_the_reconcile_client_id(state):
    gateways: dict[str, FakeIbGateway] = {}

    def factory(endpoint):
        gw = FakeIbGateway()
        gw.set_values(NetLiquidation="1000", TotalCashValue="1000")
        gw.set_position(AAPL, 3)  # the owner's own shares
        gateways[endpoint.client_id] = gw
        return gw

    config = IbkrBrokerConfig(
        gateways={
            "paper": {"host": "h", "port": 4004, "mode": "paper", "portfolios": ["pf_default"]}
        }
    )
    [result] = run_gateway_checks(
        state,
        config,
        "eod",
        clock=FakeClock(T0),
        client_factory=factory,
        publish=lambda e: None,
    )
    assert list(gateways) == [14]
    assert result.status == "clean"
    assert result.report.external["positions"] == {"AAPL.US": 3.0}


def test_the_eod_gateway_check_reads_the_flex_statement_when_configured(state, monkeypatch):
    """Roadmap 19.15: Flex is read through the shared statement cache and
    statements of other accounts are ignored."""
    from stonks.execution.brokers.ibkr import statements as st
    from stonks.execution.drift import BrokerStatement, StatementExecution

    fetched = []

    def fake_cached(client):
        fetched.append(client.settings.query_id)
        return ["flex"]

    def fake_map(_flex):
        foreign = StatementExecution(exec_id="x.1", quantity=1, order_ref="t1-s1-AAPL.US-buy")
        return BrokerStatement("U999", T0.date(), T0.date(), (foreign,))

    monkeypatch.setattr(st, "cached_statements", fake_cached)
    monkeypatch.setattr(st, "to_broker_statement", fake_map)
    monkeypatch.setenv("STONKS_IBKR_FLEX_TOKEN", "t" * 24)

    def factory(endpoint):
        gw = FakeIbGateway()
        gw.set_values(NetLiquidation="1000", TotalCashValue="1000")
        return gw

    config = IbkrBrokerConfig(
        gateways={
            "paper": {
                "host": "h",
                "port": 4004,
                "mode": "paper",
                "portfolios": ["pf_default"],
                "account_id": "DU1234567",
            }
        },
        flex={"query_id": "555"},
    )
    [result] = run_gateway_checks(
        state, config, "eod", clock=FakeClock(T0), client_factory=factory, publish=lambda e: None
    )
    assert fetched == ["555"]
    assert result.status == "clean"
    assert result.report.summary["statement"] == {"status": "ok", "statements": 0}
    assert result.report.summary["cash"]["compared"] is False


# ---- one gateway that cannot be opened -------------------------------------------------


def _two_gateways(owner="usr_somebody_else"):
    """``a`` names an owner who is not the one of its portfolio, so it is
    refused before any connection is made. ``b`` is in order."""
    base = {"host": "h", "port": 4004, "mode": "paper"}
    return {
        "a": {**base, "owner": owner, "portfolios": ["pf_default"]},
        "b": {**base, "port": 4005, "portfolios": ["pf_b"]},
    }


def _second_portfolio(state):
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, base_currency, initial_cash, status,"
        " created_at) SELECT 'pf_b', owner_id, 'B', kind, base_currency, initial_cash, 'active',"
        " created_at FROM portfolios WHERE id = 'pf_default'"
    )


def _healthy(_endpoint):
    gw = FakeIbGateway()
    gw.set_values(NetLiquidation="1000", TotalCashValue="1000")
    return gw


def test_a_refused_gateway_does_not_stop_the_checks_of_the_others(state):
    _second_portfolio(state)
    refused, checked = run_gateway_checks(
        state, IbkrBrokerConfig(gateways=_two_gateways()), "sod", clock=FakeClock(T0),
        client_factory=_healthy, publish=lambda e: None,
    )  # fmt: skip
    assert (refused.report.portfolio_id, refused.status) == ("pf_default", "fault")
    assert not refused.may_submit and "LiveTradingRefusedError" in (refused.report.detail or "")
    assert (checked.report.portfolio_id, checked.status) == ("pf_b", "clean")
    # nothing was compared, so no report may say there was no difference
    assert [r.portfolio_id for r in list_reports(state)] == ["pf_b"]


def test_a_check_that_breaks_does_not_stop_the_next_portfolio(state, monkeypatch):
    from stonks.production.live import checks

    _second_portfolio(state)
    real = checks.run_check

    def broken(state, broker, portfolio_id, kind, **kw):
        if portfolio_id == "pf_default":
            raise KeyError("a row nobody expected")
        return real(state, broker, portfolio_id, kind, **kw)

    monkeypatch.setattr(checks, "run_check", broken)
    config = IbkrBrokerConfig(
        gateways={"a": {"host": "h", "port": 4004, "mode": "paper",
                        "portfolios": ["pf_default", "pf_b"]}}
    )  # fmt: skip
    results = run_gateway_checks(
        state, config, "eod", clock=FakeClock(T0), client_factory=_healthy, publish=lambda e: None
    )
    assert [(r.report.portfolio_id, r.status) for r in results] == [
        ("pf_default", "fault"),
        ("pf_b", "clean"),
    ]


def test_the_job_names_the_refused_gateway_and_still_finishes(tmp_path, monkeypatch):
    import stonks.execution.brokers.ibkr.factory as ibkr_factory
    from stonks.scheduling import local

    settings = _settings(tmp_path, _two_gateways())
    with SqliteState(settings.state.path) as state:
        _second_portfolio(state)
    monkeypatch.setattr(ibkr_factory, "default_client_factory", _healthy)
    stamped = []
    monkeypatch.setattr(local, "_stamp_fee_rates", lambda ctx, state: stamped.append(1))
    out = LOCAL_ACTIONS.get("live_reconcile")(_ctx(settings))
    assert out.status == "failed"
    assert not out.alerted  # no check told anybody, so the job has to
    assert out.detail["statuses"] == {"pf_default": "fault", "pf_b": "clean"}
    assert list(out.detail["errors"]) == ["pf_default"]
    assert len(out.detail["reports"]) == 1 and stamped == [1]
