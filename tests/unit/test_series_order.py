"""A cut time series keeps its newest rows, everywhere a result is cut."""

from __future__ import annotations

import inspect
import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from mcp import Client

from stonks.assistant import widgets
from stonks.assistant.context import shorten
from stonks.mcp.client import ApiClient
from stonks.mcp.outside_text import outside_fields
from stonks.mcp.result_cap import MAX_BYTES, MAX_ROWS, cap_result
from stonks.mcp.series_order import NEWEST_LAST, newest_last
from stonks.mcp.server import build_server

LAST = date(2026, 12, 23)


def _bars(n: int) -> list[dict[str, Any]]:
    """``n`` daily bars ending on :data:`LAST`, oldest first. The close counts up."""
    first = datetime(LAST.year, LAST.month, LAST.day, tzinfo=UTC) - timedelta(days=n - 1)
    return [
        {
            "timestamp": (first + timedelta(days=i)).isoformat(),
            "open": i + 0.123456, "high": i + 1.123456, "low": i - 1.123456,
            "close": float(i), "adj_close": float(i), "volume": 1_000_000.0 + i,
        }
        for i in range(n)
    ]  # fmt: skip


def _days(n: int) -> list[dict[str, Any]]:
    return [
        {
            "day": (LAST - timedelta(days=n - 1 - i)).isoformat(),
            "total_value": 10_000.0 + i,
            "daily_change": 1.0,
        }
        for i in range(n)
    ]


def _series(n: int, *, truncated: bool = False) -> dict[str, Any]:
    return {
        "ticker": "AAPL.US",
        "interval": "1d",
        "bars": _bars(n),
        "truncated": truncated,
        "data_as_of": LAST.isoformat(),
    }


def _pnl(n: int, **more: Any) -> dict[str, Any]:
    rows = _days(n)
    return {
        "strategy_id": None,
        "rows": rows,
        "base_rows": rows,
        "base_currency": "USD",
        "net_flows": 0.0,
        "as_of": LAST.isoformat(),
        "returns": [{"method": "TWR", "start_day": rows[0]["day"], "end_day": rows[-1]["day"]}],
        "costs": {"total": float(n - 1)},
        **more,
    }


class _Api(ApiClient):
    """Answers each route from a table, no network."""

    def __init__(self, routes: dict[str, Any]) -> None:
        super().__init__("http://127.0.0.1", token="t")
        self._routes = routes

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._routes.get(path, {"items": []})


async def _call(routes: dict[str, Any], tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    async with Client(build_server(_Api(routes))) as client:
        result = await client.call_tool(tool, arguments)
    assert result.structured_content is not None, result
    return result.structured_content


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_the_price_card_shows_the_newest_close_of_a_long_series():
    args = {"ticker": "AAPL.US"}
    out = await _call({"/api/market/bars": _series(5000)}, "get_bars", args)
    assert len(out["bars"]) == MAX_ROWS
    assert out["bars"][-1]["close"] == 4999.0
    assert out["bars"][-1]["timestamp"].startswith(out["data_as_of"])
    assert "newest 50 of 5000" in out["truncated"]["note"]
    assert "`end`" in out["truncated"]["note"]
    card = widgets.shape("get_bars", args, out, tool_call_id="c1")
    assert card is not None
    assert "last close 4999.0" in card["fallbackMarkdown"]


@pytest.mark.anyio
async def test_the_profit_card_shows_the_newest_day_of_a_long_book():
    out = await _call({"/api/pnl": _pnl(300)}, "get_pnl", {})
    for field in ("rows", "base_rows"):
        assert out[field][-1]["day"] == LAST.isoformat()
    card = widgets.shape("get_pnl", {}, out, tool_call_id="c1")
    assert card is not None
    items = {i["label"]: i["value"] for i in card["data"]["items"]}
    assert items["Value"] == 10_299.0
    # the change is over the whole range, so the range starts on its first day
    assert items["Change over the range"] == 299.0
    assert card["data"]["from"] == (LAST - timedelta(days=299)).isoformat()
    assert card["data"]["to"] == LAST.isoformat()


def test_the_profit_card_leaves_out_a_change_it_cannot_know():
    """Without the server's change, the days kept cannot give the range's one."""
    capped = cap_result(
        _pnl(300, costs=None, returns=[], net_flows=50.0),
        offset=None, pages=False, newest=newest_last("get_pnl"),
    )  # fmt: skip
    card = widgets.shape("get_pnl", {}, capped, tool_call_id="c1")
    assert card is not None
    items = {i["label"]: i["value"] for i in card["data"]["items"]}
    assert items["Value"] == 10_299.0
    assert items["Change over the range"] is None
    assert card["data"]["from"] is None


@pytest.mark.anyio
async def test_a_test_book_and_a_status_log_keep_their_newest_rows():
    routes = {
        "/api/shadow/strategies/s1/pnl": {"strategy_id": "s1", "rows": _days(300)},
        "/api/strategies/s1/history": [
            {"id": i, "reason": "typed" if i == 79 else ""} for i in range(80)
        ],
    }
    out = await _call(routes, "get_shadow_pnl", {"strategy_id": "s1"})
    assert out["rows"][-1]["total_value"] == 10_299.0
    out = await _call(routes, "get_strategy_history", {"strategy_id": "s1"})
    assert [r["id"] for r in out["items"]] == list(range(30, 80))
    # typed text in a kept row is still marked as outside text
    assert out["outside_text"]["fields"] == ["items[].reason"]


def test_wide_rows_of_a_series_are_cut_from_the_old_end():
    value = {"bars": [{"i": i, "text": "x" * 4000} for i in range(40)]}
    out = cap_result(value, offset=None, pages=False, newest=("bars",))
    assert len(json.dumps(out).encode()) <= MAX_BYTES
    assert out["bars"][-1]["i"] == 39
    assert out["truncated"]["returned"] == len(out["bars"]) < 40


def test_the_note_says_when_the_api_held_back_even_older_rows():
    out = cap_result(_series(60, truncated=True), offset=None, pages=False, newest=("bars",))
    assert "older rows" in out["truncated"]["note"]


def test_a_tool_that_pages_keeps_its_first_rows_so_the_next_offset_is_right():
    out = cap_result({"items": _days(80)}, offset=0, pages=True, newest=("items",))
    assert out["items"][0] == _days(80)[0]
    assert out["truncated"]["next_offset"] == 50


def test_outside_text_is_found_at_both_ends_of_a_long_list():
    rows = [{"reason": ""} for _ in range(200)]
    rows[-1]["reason"] = "typed"
    assert outside_fields({"items": rows}, frozenset({"reason"})) == ["items[].reason"]


def test_the_model_reads_the_newest_rows_of_a_shortened_series():
    """The chat shortens a result again before the model reads it."""
    payload = {"ok": True, "result": _series(50)}
    short = shorten(payload, 4000, newest=newest_last("get_bars"))
    assert short.trimmed and len(short.text) <= 4000
    marker, *bars = json.loads(short.text)["result"]["bars"]
    assert marker["truncated"] is True and marker["total"] == 50
    assert marker["shown"] == len(bars)
    assert bars[-1]["close"] == 49.0
    # other lists keep their first rows, with the marker after them
    plain = json.loads(shorten({"result": {"items": _bars(50)}}, 4000).text)["result"]["items"]
    assert plain[0]["close"] == 0.0 and plain[-1]["truncated"] is True


@pytest.mark.anyio
async def test_every_declared_series_is_a_tool_without_paging():
    async with Client(build_server(_Api({}))) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(NEWEST_LAST) <= set(tools)
    for name in NEWEST_LAST:
        assert "offset" not in tools[name].input_schema["properties"], name


@pytest.mark.anyio
async def test_a_tool_that_says_oldest_first_pages_or_is_declared():
    async with Client(build_server(_Api({}))) as client:
        tools = (await client.list_tools()).tools
    #: Short lists people make by hand, not a history.
    own = {"list_ranking_systems", "list_screens", "list_portfolios", "list_watchlists"}
    for tool in tools:
        text = " ".join(inspect.cleandoc(tool.description or "").split())
        if "oldest first" in text and "offset" not in tool.input_schema["properties"]:
            assert tool.name in own or tool.name in NEWEST_LAST, tool.name
