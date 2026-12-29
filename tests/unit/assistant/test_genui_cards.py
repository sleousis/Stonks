"""Generative UI and trading cards, second wave (CHAT-GENUI-14, 15, 17, 21):
the chat never changes the registry and links to it instead, price alerts,
heavy lab jobs and watchlists wait on a preview the person confirms."""

from __future__ import annotations

import json
from typing import Any

from stonks.assistant import catalog
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.widgets import price_chart

from .chat_support import harness, run

LIFECYCLE = ("register_draft", "promote_strategy", "shadow_strategy", "retire_strategy")


def _run_once(h, cid, text="go"):
    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, text)
            await h.runtime.wait(tid)
        return tid

    return run(go)


# ---- CHAT-GENUI-14 ---------------------------------------------------------------


def test_registry_changes_are_never_offered():
    for name in LIFECYCLE:
        assert name in catalog.NEVER
        assert not catalog.can_remember(name)


def test_a_registry_refusal_links_to_the_run():
    why = catalog.why_not_offered(
        "promote_strategy", [], order_tools=False, arguments={"run_id": "lab_20261201_ab12"}
    )
    assert "/lab/ledger/lab_20261201_ab12" in why
    assert "never" in why


def test_a_registry_refusal_without_a_run_links_to_the_strategy_or_the_ledger():
    why = catalog.why_not_offered(
        "retire_strategy", [], order_tools=False, arguments={"strategy_id": "momentum_v2"}
    )
    assert "/strategies/momentum_v2" in why
    assert "/lab/ledger" in catalog.why_not_offered("register_draft", [], order_tools=False)


def test_a_registry_link_is_never_built_from_a_strange_id():
    assert catalog.registry_link({"run_id": "../admin"}) == "/lab/ledger"
    assert catalog.registry_link({"run_id": "lab_1"}) == "/lab/ledger/lab_1"


def test_the_chat_refusal_carries_the_run_id_of_an_earlier_step(tmp_path):
    """The model asks to promote right after a lab run: the refusal names the
    run the person just saw, so they can register it themselves."""
    model = FakeChatModel(
        turns=[
            Script(calls=(call("get_portfolio", {}, id="g1"),)),
            Script(calls=(call("promote_strategy", {"strategy_id": "x"}, id="p1"),)),
            Script(text="Open the run to register it."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()
    h.bridge.content = {"get_portfolio": {"run_id": "lab_20261201_ab12"}}
    _run_once(h, cid)
    row = next(
        m for m in h.store.all_messages(cid) if m.role == "tool" and "p1" in (m.tool_call_id or "")
    )
    assert "/lab/ledger/lab_20261201_ab12" in json.loads(row.content)["error"]
    assert h.bridge.calls == [("get_portfolio", {})]


# ---- CHAT-GENUI-15 and CHAT-GENUI-21 --------------------------------------------


def test_price_alerts_and_heavy_jobs_always_wait_for_confirm():
    for name in ("create_price_alert", "run_lab", "run_sweep", "start_research", "run_draft_lab"):
        assert name not in catalog.RESEARCH_WRITES
        assert not catalog.runs_without_asking(name, {})
    # light research writes still run at once
    assert catalog.runs_without_asking("run_backtest", {})
    assert catalog.runs_without_asking("validate_draft", {"draft_id": "d1"})


def test_the_confirm_payload_takes_the_server_preview():
    preview = {
        "lines": [{"label": "Instrument", "value": "AAPL.US, Apple Inc", "mono": False}],
        "job": {"trials": 20, "estimatedSeconds": 300.0},
    }
    out = catalog.confirm_payload("run_lab", {"strategy": "momentum", "budget": 20}, preview)
    assert out["kind"] == "heavy_job"
    assert out["lines"] == preview["lines"]
    assert out["job"] == {"trials": 20, "estimatedSeconds": 300.0}
    # without a preview the arguments stay the lines
    plain = catalog.confirm_payload("run_lab", {"budget": 20})
    assert plain["lines"][0]["value"] == "20" and "job" not in plain


def test_a_price_alert_waits_on_its_preview_even_in_auto_mode(tmp_path):
    seen: list[tuple[str, dict[str, Any]]] = []

    def details(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        seen.append((name, arguments))
        return {
            "lines": [
                {"label": "Instrument", "value": "AAPL.US, Apple Inc", "mono": False},
                {"label": "When", "value": "Falls below 180.00 USD", "mono": False},
                {"label": "Sent to", "value": "In the app, Push", "mono": False},
            ]
        }

    model = FakeChatModel(
        turns=[
            Script(
                calls=(call("create_price_alert", {"ticker": "AAPL.US", "above": 180}, id="a1"),)
            )
        ]
    )
    h = harness(tmp_path, model, confirm_details=details)
    cid = h.conversation(categories=["alerts"])
    assert h.store.conversation(cid).mode == "auto"
    _run_once(h, cid, "look at AAPL.US")
    assert h.bridge.calls == []  # nothing ran before Confirm
    (card,) = h.store.open_interrupts(cid)
    assert card.payload["kind"] == "price_alert"
    assert [line["label"] for line in card.payload["lines"]] == ["Instrument", "When", "Sent to"]
    assert seen == [("create_price_alert", {"ticker": "AAPL.US", "above": 180})]


def test_a_failing_preview_still_shows_the_arguments(tmp_path):
    def details(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("lake busy")

    model = FakeChatModel(
        turns=[Script(calls=(call("create_price_alert", {"ticker": "AAPL.US"}, id="a1"),))]
    )
    h = harness(tmp_path, model, confirm_details=details)
    cid = h.conversation(categories=["alerts"])
    _run_once(h, cid, "look at AAPL.US")
    (card,) = h.store.open_interrupts(cid)
    assert card.payload["lines"][0]["value"] == "AAPL.US"


# ---- CHAT-GENUI-17 ---------------------------------------------------------------


def test_watchlists_can_be_made_and_changed_through_a_confirm_card():
    tools = catalog.CATEGORIES["market"][1]
    assert {"create_watchlist", "update_watchlist"} <= tools
    for name in ("create_watchlist", "update_watchlist"):
        assert not catalog.runs_without_asking(name, {})
        assert catalog.label(name) != name
    out = catalog.confirm_payload("create_watchlist", {"name": "Chips", "tickers": ["NVDA.US"]})
    assert out["verb"] == "Create watchlist"
    assert [line["label"] for line in out["lines"]] == ["Name", "Tickers"]
    change = catalog.change_summary("create_watchlist", {"name": "Chips"}, {"id": "wl_1"})
    assert change is not None and change["summary"] == "Created watchlist Chips"
    assert change["link"] == "/watchlists"


# ---- CHAT-GENUI-23 ---------------------------------------------------------------


def _bars(**extra):
    return {
        "items": [
            {"timestamp": "2026-06-01", "close": 200.0, "adj_close": 100.0, **extra},
            {"timestamp": "2026-06-02", "close": 210.0, "adj_close": 105.0, **extra},
        ]
    }


def test_a_chart_plots_adjusted_closes_by_default_and_says_so():
    shaped = price_chart.shape("get_bars", {"ticker": "AAPL.US"}, _bars(), 20)
    assert shaped is not None
    assert [p["close"] for p in shaped.data["points"]] == [100.0, 105.0]
    assert shaped.data["adjusted"] is True and shaped.caption["adjusted"] is True


def test_a_chart_without_adjusted_closes_says_unadjusted():
    bars = {"items": [{"timestamp": "2026-06-01", "close": 200.0}]}
    shaped = price_chart.shape("get_bars", {"ticker": "AAPL.US"}, bars, 20)
    assert shaped is not None
    assert shaped.data["points"] == [{"t": "2026-06-01", "close": 200.0}]
    assert shaped.data["adjusted"] is False and shaped.caption["adjusted"] is False


def test_an_unadjusted_request_plots_the_traded_closes():
    shaped = price_chart.shape("get_bars", {"ticker": "AAPL.US", "adjusted": False}, _bars(), 20)
    assert shaped is not None
    assert [p["close"] for p in shaped.data["points"]] == [200.0, 210.0]
    assert shaped.caption["adjusted"] is False
