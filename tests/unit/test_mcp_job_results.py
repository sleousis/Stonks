"""A finished job's result reaches the caller with its figures, however long
the test ran (REQ-API-MCP-23)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from mcp import Client

from stonks.assistant.widgets.run_card import shape
from stonks.mcp.client import ApiClient
from stonks.mcp.curves import without_curves
from stonks.mcp.result_cap import MAX_BYTES, cap_result
from stonks.mcp.server import build_server

BARS = 756
LISTS = {"equity", "drawdown", "benchmark_equity", "equal_weight_equity"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _curve(start: float) -> list[dict[str, Any]]:
    day = datetime(2022, 1, 3, tzinfo=UTC)
    return [
        {"timestamp": (day + timedelta(days=i)).isoformat(), "value": start + i / 7}
        for i in range(BARS)
    ]


def _result(trades: int = 40) -> dict[str, Any]:
    return {
        "strategy_id": "momentum",
        "verdict": "pass",
        "run_id": "run-1",
        "n_trials_run": 12,
        "sharpe": 1.1,
        "trade_count": trades,
        **{name: _curve(100_000.0) for name in LISTS},
        "benchmark": {"name": "SPY.US", "final_return": 0.2},
        "summary": {"verdict": {"message": "It did better."}, "equity": _curve(1.0)},
        "trades": [
            {"ticker": "AAPL.US", "bought": f"day {i}", "note": "x" * 150} for i in range(trades)
        ],
    }


def _server(kind: str, result: dict[str, Any]):
    job = {"id": "j1", "kind": kind, "status": "succeeded", "progress": 1.0, "result": result}

    def answer(request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path == "/api/jobs/j1":
            return httpx2.Response(200, json=job)
        if path.startswith("/api/lab/ledger/"):
            return httpx2.Response(200, json={"id": "run-1", "trials": [], "outcome": result})
        assert path.endswith("/result"), path
        return httpx2.Response(200, json=result)

    transport = httpx2.MockTransport(answer)
    return build_server(ApiClient("http://127.0.0.1:8000", token="t", transport=transport))


async def _call(server: Any, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    async with Client(server) as client:
        out = (await client.call_tool(tool, args)).structured_content
    assert out is not None
    assert len(json.dumps(out).encode()) <= MAX_BYTES
    return out


@pytest.mark.anyio
async def test_a_three_year_backtest_comes_back_with_its_figures():
    out = await _call(_server("backtest", _result()), "wait_for_job", {"job_id": "j1"})
    assert "preview" not in out and "truncated" not in out
    result = out["result"]
    assert result["trade_count"] == 40
    assert result["benchmark"]["name"] == "SPY.US"
    whole = _curve(100_000.0)
    for name in LISTS:
        assert result[name] == {"first": whole[0], "last": whole[-1], "count": BARS}
    # once, not a second time inside the job
    assert "result" not in out["job"]
    assert out["job"]["status"] == "succeeded"
    assert next(iter(result)) == "summary"


@pytest.mark.anyio
async def test_the_run_card_shows_the_verdict_of_a_long_run():
    out = await _call(_server("lab_run", _result()), "wait_for_job", {"job_id": "j1"})
    card = shape("wait_for_job", {"job_id": "j1"}, out, 0)
    assert card is not None
    assert card.data["verdict"] == "passed"
    assert card.data["trials"] == 12


@pytest.mark.anyio
async def test_get_job_and_a_ledger_run_tell_a_curve_by_its_ends():
    server = _server("backtest", _result())
    job = await _call(server, "get_job", {"job_id": "j1"})
    assert job["result"]["equity"]["count"] == BARS
    assert job["result"]["trade_count"] == 40
    run = await _call(server, "get_ledger_run", {"run_id": "run-1"})
    assert run["outcome"]["benchmark_equity"]["count"] == BARS


@pytest.mark.anyio
async def test_many_trades_are_cut_and_every_figure_stays():
    out = await _call(_server("backtest", _result(trades=900)), "wait_for_job", {"job_id": "j1"})
    assert "preview" not in out
    assert out["result"]["trade_count"] == 900
    kept = out["result"]["trades"]
    assert 0 < len(kept) < 900
    assert kept[0]["bought"] == "day 0"
    note = out["truncated"]
    assert (note["returned"], note["rows"]) == (len(kept), 900)
    assert "`result.trades`" in note["note"]


def test_a_result_whose_size_is_no_list_still_becomes_a_preview():
    value = {"report": {"text": "y" * MAX_BYTES * 2, "rows": [1, 2, 3]}}
    out = cap_result(value, offset=None, pages=False)
    assert "preview" in out
    assert value["report"]["rows"] == [1, 2, 3]


def test_only_curves_are_shortened():
    rows = [{"date": "2026-01-02", "value": 1.0, "ticker": "A"}]
    assert without_curves({"rows": rows, "none": [], "n": 1}) == {"rows": rows, "none": [], "n": 1}
    days = [{"date": "2026-01-02", "value": 1.0}, {"date": "2026-01-05", "value": 2.0}]
    assert without_curves({"points": days})["points"]["count"] == 2
