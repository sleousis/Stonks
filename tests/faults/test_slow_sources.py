"""Every route over a slow source answers within the bound: the last known
value with its age, or 503 ``still_reading``, never a hang (REQ-QUAL-RES-2). One read
runs however many callers wait (REQ-QUAL-RES-3)."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from stonks.api.slow_reads import AGE_HEADER, SLOW_READ_ROUTES
from stonks.app.brokers import ALPACA_SLOW, BrokerService
from stonks.app.context import AppContext
from stonks.auth.principal import ROLE_SCOPES, Principal
from stonks.config import Settings
from tests.integration.app.conftest import AUTH

#: The wait used here, and the most a stalled answer may take. The gap is
#: for a busy test machine.
WAIT_SECONDS = 0.3
BOUND_SECONDS = 3.0
#: The wait for the read that works. A busy test machine can take longer
#: than ``WAIT_SECONDS`` over it, and "busy" would then be the right answer.
HEALTHY_WAIT_SECONDS = 30.0

#: ``operationId`` to its URL and the read under it that stalls.
ROUTES: dict[str, tuple[str, str]] = {
    "getBrokerGateways": (
        "/api/brokers/gateways",
        "stonks.app.broker_gateways.GatewayHealthService.gateways",
    ),
    "getDataCoverage": (
        "/api/market/data-coverage",
        "stonks.app.market.MarketDataService.data_coverage",
    ),
    "getHealthReport": (
        "/api/health/report",
        "stonks.app.operations.OperationsService.health_report",
    ),
    "getLiveMargin": (
        "/api/portfolios/pf_default/live/margin",
        "stonks.app.live.LiveService.margin",
    ),
    "getLiveRisk": ("/api/risk/live", "stonks.app.risk_monitor.RiskMonitorService.latest"),
    "getStrategySummary": (
        "/api/strategies/summary",
        "stonks.app.strategies.StrategyService.counts",
    ),
    "getTcaSummary": ("/api/tca/summary", "stonks.app.tca.TcaService.summary"),
    "getTodayMarkets": (
        "/api/today/markets",
        "stonks.app.today_markets.TodayMarketsService.view",
    ),
    "getPriceFreshness": (
        "/api/market/price-freshness",
        "stonks.app.market.MarketDataService.price_freshness",
    ),
    "listCoverage": ("/api/market/coverage", "stonks.app.market.MarketDataService.coverage"),
    "listShadowPnl": (
        "/api/shadow/pnl",
        "stonks.app.operations.OperationsService.shadow_pnl_summaries",
    ),
}


@pytest.fixture(autouse=True)
def _short_wait(settings):
    settings.api.slow_read_wait_seconds = WAIT_SECONDS


def test_every_slow_read_route_is_stalled_here():
    assert set(ROUTES) == set(SLOW_READ_ROUTES)


def test_the_shipped_wait_is_three_seconds():
    assert Settings().api.slow_read_wait_seconds == 3.0


@pytest.mark.parametrize("operation", sorted(ROUTES))
def test_a_stalled_source_gets_busy_then_the_last_known_answer(
    client, settings, faults, monkeypatch, operation
):
    url, read = ROUTES[operation]
    paths = client.app.openapi()["paths"]
    assert any(op.get("operationId") == operation for p in paths.values() for op in p.values())

    def stalled():
        started = time.monotonic()
        response = client.get(url, headers=AUTH)
        assert time.monotonic() - started < BOUND_SECONDS
        return response

    slow_reads = client.app.state.services.slow_reads
    with faults.hanging() as hang, monkeypatch.context() as patch:
        patch.setattr(read, hang)
        nothing_yet = stalled()
    assert nothing_yet.status_code == 503, nothing_yet.text
    assert nothing_yet.json()["code"] == "still_reading"
    assert int(nothing_yet.headers["Retry-After"]) > 0
    assert slow_reads.wait_idle(30)

    settings.api.slow_read_wait_seconds = HEALTHY_WAIT_SECONDS
    fresh = client.get(url, headers=AUTH)
    settings.api.slow_read_wait_seconds = WAIT_SECONDS
    assert fresh.status_code == 200, fresh.text
    assert AGE_HEADER not in fresh.headers

    with faults.hanging() as hang, monkeypatch.context() as patch:
        patch.setattr(read, hang)
        last_known = stalled()
        assert last_known.status_code == 200
        assert int(last_known.headers[AGE_HEADER]) >= 0
        assert last_known.json().keys() == fresh.json().keys()
    assert slow_reads.wait_idle(30)


def test_the_app_still_serves_while_a_source_is_stalled(client, faults, monkeypatch):
    """Many tabs on a stalled page hold one thread for the read, and every
    other route answers."""
    url, read = ROUTES["listCoverage"]
    with faults.hanging() as hang, monkeypatch.context() as patch:
        patch.setattr(read, hang)
        with ThreadPoolExecutor(12) as tabs:
            answers = list(tabs.map(lambda _: client.get(url, headers=AUTH), range(12)))
        assert {a.status_code for a in answers} == {503}
        reading = [t for t in threading.enumerate() if t.name == "stonks-refresh-coverage"]
        assert len(reading) == 1
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/strategies", headers=AUTH).status_code == 200
    assert client.app.state.services.slow_reads.wait_idle(30)


# ---- the Alpaca status -----------------------------------------------------------


def _owner() -> Principal:
    from stonks.accounts.models import DEFAULT_OWNER_ID, Role

    return Principal(
        user_id=DEFAULT_OWNER_ID,
        kind="human",
        role=Role.ADMIN,
        scopes=frozenset(ROLE_SCOPES[Role.ADMIN]),
        mfa_fresh=False,
        via="session",
    )


@pytest.fixture
def alpaca(settings, seeded, monkeypatch):
    monkeypatch.setattr("stonks.app.brokers.SLOW_READ_WAIT_SECONDS", WAIT_SECONDS)
    settings.brokers.kind = "alpaca"
    settings.brokers.alpaca.api_key = "k"
    settings.brokers.alpaca.secret_key = "s"
    return AppContext(settings)


def test_a_broker_that_times_out_is_an_answer_not_an_error(alpaca, faults):
    service = BrokerService(alpaca, connector=lambda _s: faults.broker_timeout())
    status = service.alpaca_status(_owner())
    assert not status.connected and "did not answer in time" in (status.error or "")
    assert not status.refreshing


def test_callers_never_queue_behind_a_slow_broker(alpaca, faults):
    with faults.hanging() as hang:
        asked = []

        def connect(_settings):
            asked.append(1)
            return hang()

        service = BrokerService(alpaca, connector=connect)
        started = time.monotonic()
        with ThreadPoolExecutor(8) as callers:
            answers = list(callers.map(lambda _: service.alpaca_status(_owner()), range(8)))
        assert time.monotonic() - started < BOUND_SECONDS  # side by side, not one by one
        assert len(asked) == 1
    assert {a.error for a in answers} == {ALPACA_SLOW}
    assert all(a.refreshing and not a.connected for a in answers)


# ---- screens ---------------------------------------------------------------------


def test_the_same_screen_runs_once_for_everyone_who_asks(services, monkeypatch):
    from datetime import date

    import stonks.app.screener as screener_mod
    from stonks.screener import ScreenSpec

    run_screen = screener_mod.run_screen
    started, release = threading.Event(), threading.Event()
    runs = []

    def slow(*args, **kwargs):
        runs.append(1)
        started.set()
        assert release.wait(30)
        return run_screen(*args, **kwargs)

    monkeypatch.setattr(screener_mod, "run_screen", slow)
    spec, day = ScreenSpec(), date(2026, 3, 31)
    with ThreadPoolExecutor(4) as people:
        asked = [people.submit(services.screener._run, spec, day) for _ in range(4)]
        assert started.wait(30)
        release.set()
        results = [a.result(timeout=30) for a in asked]
    assert len(runs) == 1
    assert len({r.model_copy(update={"cached": False}).model_dump_json() for r in results}) == 1
