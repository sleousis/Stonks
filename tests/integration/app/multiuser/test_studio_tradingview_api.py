"""A rule strategy as a TradingView script over the API and the shell
(REQ-FLOW-SHARE-4 to -7): whose it is, what it refuses, what it leaves out."""

from __future__ import annotations

import copy
import json
from typing import Any

from stonks.store.state import SqliteState
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH
from tests.integration.app.test_studio import GOOD_CODE, TREND
from tests.unit.flow.kit import dip

DRAFTS = "/api/studio/drafts"


def _get(client, person: dict[str, Any], path: str, status: int = 200) -> dict[str, Any]:
    resp = client.get(path, headers=person["headers"])
    assert resp.status_code == status, resp.text
    return resp.json()


def _draft(client, person: dict[str, Any], **body: Any) -> str:
    resp = client.post(
        DRAFTS, json={"name": "Trend", "spec": TREND} | body, headers=person["headers"]
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _rows(settings, table: str) -> list[dict[str, Any]]:
    with SqliteState(settings.state.path) as state:
        return [dict(r) for r in state.sql(f"SELECT * FROM {table}")]


def test_a_draft_becomes_a_script_with_what_it_leaves_out(client, people, settings) -> None:
    draft_id = _draft(client, people["alice"], name='Trend "two"')
    before = _rows(settings, "strategy_drafts")
    view = _get(client, people["alice"], f"{DRAFTS}/{draft_id}/tradingview")
    assert view["script"].startswith('//@version=6\n// Strategy: Trend "two"\n')
    assert "draft, version 1" in view["script"] and view["version"] == "draft, version 1"
    assert view["made_on"] in view["script"]
    assert view["filename"] == "trend-two-v1.pine"
    assert view["pine_version"] == 6 and view["refused"] == []
    assert [n["id"] for n in view["missing"]] == ["ranking", "risk_rules"]
    assert {n["id"] for n in view["different"]} >= {"prices", "history", "size", "costs"}
    for note in (*view["missing"], *view["different"]):
        assert note["text"]["en"] and note["text"]["el"]
    # the shipped equity cost: a fee and half the spread
    assert "commission_value = 0.025" in view["script"]
    assert _rows(settings, "strategy_drafts") == before  # reading changes nothing


def test_the_script_follows_the_saved_version(client, people) -> None:
    draft_id = _draft(client, people["alice"])
    spec = copy.deepcopy(TREND)
    spec["indicators"][0]["period"] = 9
    resp = client.patch(
        f"{DRAFTS}/{draft_id}", json={"spec": spec}, headers=people["alice"]["headers"]
    )
    assert resp.status_code == 200, resp.text
    view = _get(client, people["alice"], f"{DRAFTS}/{draft_id}/tradingview")
    assert "draft, version 2" in view["script"]
    assert "ta.sma(close, 9)" in view["script"]


def test_another_persons_draft_is_not_there(client, people) -> None:
    draft_id = _draft(client, people["alice"])
    _get(client, people["bob"], f"{DRAFTS}/{draft_id}/tradingview", 404)
    _get(client, people["bob"], f"{DRAFTS}/draft_nope/tradingview", 404)


def test_rules_without_an_honest_form_answer_with_the_reason(client, people) -> None:
    spec = copy.deepcopy(TREND)
    spec["indicators"].append({"id": "roe", "kind": "roe"})
    spec["entry"]["right"] = {"type": "indicator", "id": "roe"}
    draft_id = _draft(client, people["alice"], spec=spec)
    view = _get(client, people["alice"], f"{DRAFTS}/{draft_id}/tradingview")
    assert view["script"] is None
    assert [n["id"] for n in view["refused"]] == ["company_figure"]


def test_a_draft_made_of_blocks_exports_what_it_runs_as(client, people) -> None:
    resp = client.post(
        DRAFTS,
        json={"name": "Dip", "flow": dip()},
        headers=people["alice"]["headers"],
    )
    assert resp.status_code == 201, resp.text
    view = _get(client, people["alice"], f"{DRAFTS}/{resp.json()['id']}/tradingview")
    assert view["script"] is not None


def test_a_strategy_exports_the_rules_it_was_registered_with(client, people, settings) -> None:
    with SqliteState(settings.state.path) as state:
        for sid, path in (
            ("trend_1a2b3c4d", RULE_STRATEGY_CLASS_PATH),
            ("code_1a2b3c4d", "stonks.strategies.examples.momentum:MomentumStrategy"),
        ):
            state.sql(
                "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
                " VALUES (?, ?, ?, 'shadow', '2026-01-02T00:00:00Z', '2026-01-02T00:00:00Z')",
                [sid, path, json.dumps({"spec": TREND} if "trend" in sid else {})],
            )
    view = _get(client, people["bob"], "/api/studio/strategies/trend_1a2b3c4d/tradingview")
    assert "strategy trend_1a2b3c4d" in view["script"]
    assert view["filename"].endswith("-1a2b3c4d.pine")
    problem = _get(client, people["bob"], "/api/studio/strategies/code_1a2b3c4d/tradingview", 422)
    assert "written in Python" in problem["detail"]
    _get(client, people["bob"], "/api/studio/strategies/none/tradingview", 404)


def test_code_drafts_are_refused(client, people, settings) -> None:
    settings.api.allow_code_strategies = True
    draft_id = _draft(client, people["alice"], kind="code", spec={}, source_code=GOOD_CODE)
    problem = _get(client, people["alice"], f"{DRAFTS}/{draft_id}/tradingview", 422)
    assert "written in Python" in problem["detail"]
