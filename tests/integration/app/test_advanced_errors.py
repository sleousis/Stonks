"""No route, MCP tool or job for options, the intraday engine, streaming or
forecasts hands out a raw exception (REQ-ADV-XC-5): everyone reads a plain
sentence, and the raw error goes to admins only."""

from __future__ import annotations

import json
from datetime import date

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from mcp import Client

from stonks.api import create_app
from stonks.api.routers import charts, live, options, risk, stream
from stonks.app.engine_books import EngineBooksService
from stonks.app.engine_control import EngineControlService
from stonks.app.forecast_fan import ForecastFanService
from stonks.app.intraday_pnl import IntradayPnlService
from stonks.app.jobs import JOB_CRASH_MESSAGE
from stonks.app.option_strategies import OptionStrategyService
from stonks.app.options import OptionsService
from stonks.app.options_live import OptionsLiveService
from stonks.app.stream import StreamService
from stonks.mcp.server import build_server
from stonks.options.live.run import BROKER_UNAVAILABLE, run_options_live
from stonks.options.live.settings import OptionsLiveSettings
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.conftest import (  # noqa: F401 - fixtures
    app,
    auth,
    box,
    client,
    people,
)
from tests.integration.app.test_api import AUTH, LOOPBACK, _wait_job
from tests.integration.app.test_api_options import seed_option_lake
from tests.integration.app.test_mcp_server import _api, call_error

#: What a raw error would leak: a path, SQL and a library's class name.
SECRET = "C:/srv/lake.duckdb SELECT * FROM secrets"

BACKTEST = {
    "strategy": "vertical_spread",
    "underlyings": ["UP.US"],
    "start": "2026-01-02",
    "end": "2026-03-31",
    "validation": False,
}
PAYOFF = {"underlying": "UP.US", "structure": "bull_call_spread"}

#: Every route of the area with a request that passes validation.
CALLS: dict[tuple[str, str], dict] = {
    ("GET", "/api/options/underlyings"): {},
    ("GET", "/api/options/chains/{underlying}"): {},
    ("GET", "/api/options/strategies"): {},
    ("GET", "/api/options/structures"): {},
    ("POST", "/api/options/payoff"): {"json": PAYOFF},
    ("GET", "/api/options/volatility/{underlying}"): {},
    ("GET", "/api/options/covered-calls"): {},
    ("POST", "/api/options/backtests"): {"json": BACKTEST},
    ("GET", "/api/options/backtests/{job_id}/result"): {},
    ("GET", "/api/options/runs"): {},
    ("POST", "/api/options/runs"): {
        "json": {"strategy": "vertical_spread", "underlyings": ["UP.US"]}
    },
    ("POST", "/api/options/runs/evaluate"): {},
    ("GET", "/api/options/runs/{run_id}"): {},
    ("POST", "/api/options/runs/{run_id}/stop"): {"json": {"reason": "a test"}},
    ("GET", "/api/stream/status"): {},
    ("GET", "/api/stream/engine-books"): {},
    ("POST", "/api/stream/engine-books/{book_id}/stop"): {"json": {"reason": "a test"}},
    ("GET", "/api/stream/engine"): {},
    ("POST", "/api/stream/engine/start"): {"json": {"reason": "a test"}},
    ("POST", "/api/stream/engine/stop"): {"json": {"reason": "a test"}},
    ("GET", "/api/stream/engine/history"): {},
    ("GET", "/api/risk/intraday"): {},
    ("GET", "/api/portfolios/{portfolio_id}/live/options"): {},
    ("PUT", "/api/portfolios/{portfolio_id}/live/options/approval"): {
        "json": {"level": "covered", "reason": "a test"}
    },
    ("POST", "/api/portfolios/{portfolio_id}/live/options/strategy"): {
        "json": {"paper_run_id": "r1", "reason": "a test"}
    },
    ("GET", "/api/portfolios/{portfolio_id}/live/options/documents"): {},
    ("POST", "/api/portfolios/{portfolio_id}/live/options/documents"): {
        "json": {"underlying": "UP.US", "known": True, "note": "a test"}
    },
    ("GET", "/api/charts/forecast-models"): {},
    ("GET", "/api/charts/{ticker}/forecast"): {},
}
PATH_VALUES = {
    "underlying": "UP.US",
    "ticker": "UP.US",
    "job_id": "j1",
    "book_id": "b1",
    "run_id": "r1",
    "portfolio_id": "pf_default",
}
#: Reads its result through the jobs service, which has its own tests.
VIA_JOBS = ("GET", "/api/options/backtests/{job_id}/result")
#: Ask for a fresh second factor before the service is reached.
STEP_UP = (
    ("PUT", "/api/portfolios/{portfolio_id}/live/options/approval"),
    ("POST", "/api/portfolios/{portfolio_id}/live/options/strategy"),
    ("POST", "/api/portfolios/{portfolio_id}/live/options/documents"),
)
EXPECTED = {VIA_JOBS: 404, **dict.fromkeys(STEP_UP, 403)}
#: The MCP tools of the area, each a thin call of one route above.
TOOLS = {
    "list_option_underlyings": {},
    "get_option_chain": {"underlying": "UP.US"},
    "list_option_strategies": {},
    "list_option_runs": {},
    "list_option_structures": {},
    "get_option_payoff": PAYOFF,
    "get_option_volatility": {"underlying": "UP.US"},
    "run_options_backtest": BACKTEST,
    "get_stream_status": {},
    "get_options_live": {"portfolio_id": "pf_default"},
}


def area_routes() -> set[tuple[str, str]]:
    """The area's routes as the routers declare them, so a new one fails
    this file until it is covered."""
    found = set()
    for router, keep in (
        (options.router, lambda p: True),
        (stream.router, lambda p: True),
        (risk.router, lambda p: p.endswith("/intraday")),
        (live.router, lambda p: "/live/options" in p),
        (charts.router, lambda p: "forecast" in p),
    ):
        for r in router.routes:
            if isinstance(r, APIRoute) and keep(r.path):
                found |= {(m, r.path) for m in r.methods}
    return found


@pytest.fixture
def broken(monkeypatch):
    """Every public method of the area's services raises."""

    def boom(*args, **kwargs):
        raise RuntimeError(SECRET)

    for cls in (
        OptionsService,
        OptionStrategyService,
        StreamService,
        EngineBooksService,
        EngineControlService,
        IntradayPnlService,
        OptionsLiveService,
        ForecastFanService,
    ):
        for name, member in list(vars(cls).items()):
            if callable(member) and not name.startswith("_"):
                monkeypatch.setattr(cls, name, boom)


@pytest.fixture
def local(settings, seeded, fake_source):
    settings.api.allowed_hosts = ["testserver"]
    seed_option_lake(settings.lake.path)
    application = create_app(settings, source_factory=lambda: fake_source)
    with TestClient(application, client=LOOPBACK, raise_server_exceptions=False) as c:
        yield c


def test_every_route_of_the_area_is_covered_here():
    assert area_routes() == set(CALLS)


def test_a_crash_in_any_route_answers_with_no_raw_text(local, broken):
    for key, request in CALLS.items():
        method, path = key
        resp = local.request(method, path.format(**PATH_VALUES), headers=AUTH, **request)
        assert resp.status_code == EXPECTED.get(key, 500), (key, resp.text)
        assert resp.headers["content-type"].startswith("application/problem+json")
        assert resp.json()["detail"], key
        assert "secrets" not in resp.text and "RuntimeError" not in resp.text, key


@pytest.mark.anyio
async def test_a_crash_behind_any_mcp_tool_answers_with_no_raw_text(local, broken):
    async with Client(build_server(_api(local), max_wait_seconds=5)) as mcp:
        for name, args in TOOLS.items():
            text = await call_error(mcp, name, args)
            assert "internal server error" in text, (name, text)
            assert "secrets" not in text and "RuntimeError" not in text, name


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_a_crashed_options_backtest_is_plain_for_the_trader_and_raw_for_an_admin(
    client,  # noqa: F811
    people,  # noqa: F811
    settings,
    monkeypatch,
):
    seed_option_lake(settings.lake.path)

    def boom(*args, **kwargs):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(OptionsService, "run_backtest", boom)
    alice, ada = people["alice"]["headers"], people["ada"]["headers"]
    started = client.post("/api/options/backtests", json=BACKTEST, headers=alice)
    assert started.status_code == 202, started.text
    client.headers.update(alice)
    job = _wait_job(client, started.json()["id"])
    assert job["status"] == "failed" and job["error"] == JOB_CRASH_MESSAGE
    assert job.get("error_detail") is None and "secrets" not in json.dumps(job)
    seen = client.get(f"/api/jobs/{job['id']}", headers=ada).json()
    assert SECRET in seen["error_detail"]


def test_a_failed_options_live_run_is_plain_on_the_schedule(
    client,  # noqa: F811
    people,  # noqa: F811
    settings,
):
    def no_broker(portfolio_id):
        raise ConnectionError(SECRET)

    day = date(2026, 10, 15)
    at = f"{day}T21:00:00+00:00"
    with SqliteState(settings.state.path) as state:
        result = run_options_live(
            state,
            no_broker,
            settings=OptionsLiveSettings(live=True),
            as_of=day,
            portfolio_ids=["pf_default"],
        )
        assert result.errors == {"pf_default": BROKER_UNAVAILABLE}
        state.execute(
            "INSERT INTO scheduled_runs (id, job_name, action, run_key, scheduled_for, as_of,"
            " status, catch_up, instance_id, started_at, finished_at, detail_json)"
            " VALUES ('r1', 'options_live', 'options_live', 'k1', ?, ?, 'failed', 0, 'i1', ?, ?, ?)",
            [at, str(day), at, at, json.dumps(result.detail())],
        )

    def run_of(who: str) -> dict:
        body = client.get("/api/schedule", headers=people[who]["headers"]).json()
        return next(r for r in body["recent"] if r["id"] == "r1")["detail"]["portfolios"][
            "pf_default"
        ]

    for who in ("vic", "alice"):
        seen = run_of(who)
        assert seen["reason"] == BROKER_UNAVAILABLE and "error_detail" not in seen
    assert SECRET in run_of("ada")["error_detail"]
