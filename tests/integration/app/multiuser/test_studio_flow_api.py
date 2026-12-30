"""A strategy draft as blocks over the API (docs/requirements/flow.md):
opening, editing at a revision, testing, access and what stays untouched."""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

import pytest

from stonks.store.state import SqliteState
from stonks.strategies.flow import block_registry
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH
from stonks.strategies.rules import TEMPLATES, validate_spec
from tests.integration.app.test_studio import GOOD_CODE, TREND
from tests.unit.flow.kit import dip

WINDOW = {"universe": ["UP.US", "DOWN.US"], "start": "2025-11-01", "end": "2026-04-01"}
DRAFTS = "/api/studio/drafts"


@pytest.fixture
def alice(client, people):
    return _Caller(client, people["alice"]["headers"])


class _Caller:
    def __init__(self, client, headers: dict[str, str]) -> None:
        self.client, self.headers = client, headers

    def send(self, method: str, path: str, status: int = 200, **body: Any) -> Any:
        resp = self.client.request(method, path, json=body or None, headers=self.headers)
        assert resp.status_code == status, resp.text
        return resp.json()

    def draft(self, **body: Any) -> str:
        return self.send("POST", DRAFTS, 201, **({"name": "Trend", "spec": TREND} | body))["id"]

    def flow(self, draft_id: str) -> dict[str, Any]:
        return self.send("GET", f"{DRAFTS}/{draft_id}/flow")

    def edit(self, draft_id: str, *edits: dict[str, Any], status: int = 200, revision: str = ""):
        revision = revision or self.flow(draft_id)["revision"]
        path = f"{DRAFTS}/{draft_id}/flow/edits"
        return self.send("POST", path, status, revision=revision, edits=list(edits))

    def backtest(self, draft_id: str) -> dict[str, Any]:
        return self.done(self.send("POST", f"{DRAFTS}/{draft_id}/backtests", 202, **WINDOW))

    def done(self, job: dict[str, Any]) -> dict[str, Any]:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            job = self.send("GET", f"/api/jobs/{job['id']}")
            if job["status"] in ("succeeded", "failed", "cancelled"):
                assert job["status"] == "succeeded", job["error"]
                return job
            time.sleep(0.05)
        raise AssertionError("the job did not finish")


def _stored(settings, draft_id: str) -> dict[str, Any]:
    with SqliteState(settings.state.path) as state:
        return dict(state.sql("SELECT * FROM strategy_drafts WHERE id = ?", [draft_id])[0])


def _ids(flow: dict[str, Any]) -> list[str]:
    return [b["id"] for b in flow["document"]["blocks"]]


# ---- opening --------------------------------------------------------------------


def test_an_old_draft_opens_as_blocks_and_stays_as_it_was(alice, settings):
    draft_id = alice.draft()
    before = _stored(settings, draft_id)
    flow = alice.flow(draft_id)
    assert flow["format"] == "rules" and flow["left_out"] == []
    assert _ids(flow) == ["names", "fast", "slow", "buy", "hold", "size", "out"]
    assert flow["check"]["ready"] and flow["check"]["problems"] == []
    assert flow["check"]["rules"] == {**validate_spec(TREND).model_dump(), "name": "Trend"}
    assert _stored(settings, draft_id) == before


def test_moving_a_block_keeps_the_old_rules(alice, settings):
    draft_id = alice.draft()
    before = _stored(settings, draft_id)
    flow = alice.flow(draft_id)
    moved = alice.edit(draft_id, {"op": "set_view", "id": "fast", "view": {"x": 40, "y": 8}})
    after = _stored(settings, draft_id)
    assert after["flow_json"] is None and after["spec_json"] == before["spec_json"]
    assert moved["view"]["fast"]["x"] == 40 and moved["format"] == "rules"
    assert moved["check"]["meaning"] == flow["check"]["meaning"]
    assert moved["revision"] != flow["revision"]


def test_an_unfinished_old_draft_opens(alice):
    draft_id = alice.draft(spec={"name": "x", "indicators": [{"id": "a", "kind": "oops"}]})
    flow = alice.flow(draft_id)
    assert flow["left_out"] == ["indicators[0]"] and not flow["check"]["ready"]
    assert alice.flow(alice.draft(spec={}))["document"]["blocks"] == []


def test_a_python_draft_has_no_blocks(alice, settings):
    settings.api.allow_code_strategies = True
    draft_id = alice.draft(kind="code", spec={}, source_code=GOOD_CODE)
    body = alice.send("GET", f"{DRAFTS}/{draft_id}/flow", 422)
    assert body["detail"] == "A strategy written in Python has no blocks."


# ---- editing ----------------------------------------------------------------------


def test_an_edit_changes_the_rules_the_draft_runs_as(alice):
    draft_id = alice.draft()
    edit = {"op": "set_fields", "id": "fast", "set": {"period": 7}}
    saved = alice.edit(draft_id, edit, {"op": "set_text", "name": " Faster "})
    draft = alice.send("GET", f"{DRAFTS}/{draft_id}")
    assert draft["format"] == "blocks" and draft["name"] == "Faster"
    assert draft["spec"]["indicators"][0] == {
        "id": "fast",
        "kind": "sma",
        "period": 7,
        "source": "close",
    }
    assert draft["spec"]["name"] == "Faster"

    back = alice.edit(draft_id, *saved["undo"], revision=saved["revision"])
    assert back["document"]["blocks"][1]["set"]["period"] == 5
    assert back["document"]["name"] == "Trend" and back["format"] == "blocks"


def test_a_change_on_an_old_revision_is_refused(alice):
    draft_id = alice.draft()
    old = alice.flow(draft_id)["revision"]
    alice.edit(draft_id, {"op": "set_fields", "id": "fast", "set": {"period": 7}})
    body = alice.edit(draft_id, {"op": "remove_block", "id": "fast"}, status=409, revision=old)
    now = alice.flow(draft_id)
    assert (body["code"], body["revision"]) == ("draft_changed", now["revision"])
    assert "fast" in _ids(now)


def test_the_form_also_moves_the_revision(alice):
    """A page left open on the old form cannot lose a change of the blocks."""
    draft_id = alice.draft()
    old = alice.flow(draft_id)["revision"]
    alice.send("PATCH", f"{DRAFTS}/{draft_id}", name="Renamed")
    alice.edit(draft_id, {"op": "remove_block", "id": "fast"}, status=409, revision=old)


def test_one_bad_edit_saves_nothing_and_says_why_in_both_languages(alice, settings):
    draft_id = alice.draft()
    before = _stored(settings, draft_id)
    body = alice.edit(
        draft_id,
        {"op": "set_fields", "id": "fast", "set": {"period": 7}},
        {"op": "connect", "to": "hold", "input": "buy", "from": "fast"},
        status=422,
    )
    assert _stored(settings, draft_id) == before
    assert body["code"] == "flow_refused"
    assert body["detail"] == (
        "The average price is a number. Buy needs a yes or no. Add a comparison?"
    )
    (problem,) = body["errors"]
    assert problem["blocks"] == ["hold", "fast"] and problem["field"] == "in.buy"
    assert problem["message"]["el"].startswith("Η μέση τιμή είναι αριθμός.")
    # One tap: the edits of the fix, sent as they are, are taken.
    assert alice.edit(draft_id, *problem["fix"]["edits"])["format"] == "blocks"


def test_an_edit_that_is_no_edit_is_a_plain_422(alice):
    draft_id = alice.draft()
    for edit in ({"op": "run"}, {"op": "set_view", "id": "a", "view": {"colour": "url(x)"}}):
        assert alice.edit(draft_id, edit, status=422)["title"]
    assert alice.edit(draft_id, {"op": "set_text", "name": "  "}, status=422)["detail"]


# ---- testing ------------------------------------------------------------------------


def test_a_drawn_strategy_trades_like_the_rules_it_came_from(alice):
    draft_id = alice.draft()
    rules = alice.backtest(draft_id)["result"]
    alice.edit(draft_id, {"op": "set_text", "description": "Now as blocks."})
    assert alice.send("GET", f"{DRAFTS}/{draft_id}")["format"] == "blocks"
    blocks = alice.backtest(draft_id)["result"]
    assert rules["trades"] and blocks["trades"] == rules["trades"]
    assert blocks["equity"] == rules["equity"]


def test_moving_a_block_is_no_try(alice):
    draft_id = alice.draft()
    alice.backtest(draft_id)
    path = f"{DRAFTS}/{draft_id}/backtests"
    tries = alice.send("GET", path)["n_tries"]
    alice.edit(draft_id, {"op": "set_view", "id": "fast", "view": {"colour": "blue"}})
    assert alice.send("GET", path)["n_tries"] == tries == 1


def test_an_unfinished_strategy_names_the_block_when_tested(alice):
    draft_id = alice.draft()
    alice.edit(draft_id, {"op": "disconnect", "to": "hold", "input": "buy"})
    assert alice.send("GET", f"{DRAFTS}/{draft_id}")["spec"] == {}
    for path, body in (("backtests", WINDOW), ("lab-runs", WINDOW), ("register", {})):
        answer = alice.send("POST", f"{DRAFTS}/{draft_id}/{path}", 422, **body)
        assert answer["code"] == "flow_unfinished", path
        assert answer["errors"][0]["blocks"] == ["hold"]
    checked = alice.send("POST", f"{DRAFTS}/{draft_id}/validate")
    assert not checked["valid"] and checked["issues"][0]["path"] == "hold.in.buy"


def test_a_lab_run_writes_its_hypothesis_into_the_blocks(alice):
    draft_id = alice.draft()
    alice.edit(draft_id, {"op": "set_fields", "id": "fast", "set": {"period": 7}})
    why = "Slow money follows a move that fast money started."
    alice.send("POST", f"{DRAFTS}/{draft_id}/lab-runs", 202, **WINDOW, budget=1, hypothesis=why)
    flow = alice.flow(draft_id)
    assert flow["document"]["hypothesis"] == why and "fast" in _ids(flow)


# ---- clients that know only rules -------------------------------------------------------


def test_a_rule_spec_sent_to_blocks_changes_the_blocks(alice):
    draft_id = alice.draft()
    start = alice.edit(
        draft_id,
        {"op": "set_view", "id": "slow", "view": {"x": 5}},
        {"op": "set_text", "description": "d"},
    )
    spec = alice.send("GET", f"{DRAFTS}/{draft_id}")["spec"]
    spec["indicators"][1]["period"] = 30
    spec["risk"]["stop_loss_pct"] = 0.1
    after = alice.send("PATCH", f"{DRAFTS}/{draft_id}", spec=spec)
    flow = alice.flow(draft_id)
    assert after["spec"] == flow["check"]["rules"] == spec
    assert _ids(flow) == _ids(start) and flow["view"]["slow"]["x"] == 5


def test_a_rule_spec_sent_to_an_old_draft_changes_the_same_document(alice, settings):
    """REQ-FLOW-DOC-1: the API and MCP write the document the map and the
    steps read, also on a draft nobody opened as blocks yet."""
    draft_id = alice.draft()
    alice.edit(draft_id, {"op": "set_view", "id": "slow", "view": {"x": 5}})
    spec = json.loads(json.dumps(TREND)) | {
        "tunables": [{"path": "indicators[1].period", "low": 20, "high": 40}]
    }
    spec["indicators"][1]["period"] = 30
    after = alice.send("PATCH", f"{DRAFTS}/{draft_id}", spec=spec)
    flow = alice.flow(draft_id)
    assert after["format"] == flow["format"] == "blocks"
    assert flow["view"]["slow"]["x"] == 5
    slow = next(b for b in flow["document"]["blocks"] if b["id"] == "slow")
    assert (slow["set"]["period"], slow["try"]) == (30, {"period": [20, 40]})
    assert after["spec"] == flow["check"]["rules"]
    # the same rules sent again, as after a lost answer, change nothing
    stored = _stored(settings, draft_id)
    again = alice.send("PATCH", f"{DRAFTS}/{draft_id}", spec=spec, base_revision=1)
    assert again["revision"] == after["revision"] and _stored(settings, draft_id) == stored


def test_unfinished_rules_stay_rules_until_blocks_can_hold_them(alice):
    draft_id = alice.draft()
    after = alice.send("PATCH", f"{DRAFTS}/{draft_id}", spec={"version": 1, "indicators": "soon"})
    assert after["format"] == "rules" and after["spec"]["indicators"] == "soon"


def test_the_lab_tries_the_values_marked_on_a_block(alice):
    """REQ-STRAT-STUDIO-20, from the block to the trials."""
    draft_id = alice.draft()
    mark = {"op": "set_try", "id": "fast", "field": "period", "low": 3, "high": 8}
    saved = alice.edit(draft_id, mark)
    assert saved["check"]["ready"]
    assert saved["undo"] == [mark | {"low": None, "high": None}]
    job = alice.send(
        "POST",
        f"{DRAFTS}/{draft_id}/lab-runs",
        202,
        **WINDOW,
        budget=4,
        survival_tests=["deflated_sharpe"],
        hypothesis="Winners keep winning for months",
        premortem="Chop",
    )
    result = alice.done(job)["result"]
    assert result["n_trials_run"] == 4
    assert 3 <= result["best_params"]["spec"]["indicators"][0]["period"] <= 8


def test_a_rule_spec_never_drops_a_block(alice):
    draft_id = alice.draft()
    alice.edit(draft_id, {"op": "add_block", "block": {"id": "idea", "kind": "decide.when"}})
    spec = alice.send("GET", f"{DRAFTS}/{draft_id}")["spec"]
    spec["rank"]["by"] = "slow"
    body = alice.send("PATCH", f"{DRAFTS}/{draft_id}", 409, spec=spec)
    assert body["code"] == "draft_is_blocks"
    assert "idea" in _ids(alice.flow(draft_id))


def test_a_draft_can_start_as_blocks_and_stonks_dates_the_list(alice):
    document = dip()
    document["blocks"][0] = {
        "id": "names",
        "kind": "names.typed",
        "v": 1,
        "set": {"tickers": ["UP.US"], "made_on": "1999-01-01"},
    }
    draft_id = alice.draft(spec={}, flow=document, name="Mine")
    flow = alice.flow(draft_id)
    (note,) = flow["notes"]
    assert flow["document"]["name"] == "Mine" and flow["check"]["ready"]
    assert note["block"] == "names" and note["made_on"] > "2020"
    assert note["text"]["en"].startswith("Chosen knowing what happened later. List made on 2")
    document["blocks"].append(document["blocks"][1])
    body = alice.send("POST", DRAFTS, 422, name="Twice", flow=document)
    assert body["code"] == "flow_refused" and body["errors"][0]["blocks"] == ["rsi"]
    alice.send("POST", DRAFTS, 422, name="Both", flow=document, spec=TREND)


# ---- access (REQ-FLOW-SAFE-2) ---------------------------------------------------------------


def test_another_persons_blocks_are_not_found(alice, client, people):
    draft_id = alice.draft()
    revision = alice.flow(draft_id)["revision"]
    move = {"op": "set_view", "id": "fast", "view": None}
    for name, status in (("bob", 404), ("ada", 200)):
        other = _Caller(client, people[name]["headers"])
        other.send("GET", f"{DRAFTS}/{draft_id}/flow", status)
        path = f"{DRAFTS}/{draft_id}/flow/edits"
        other.send("POST", path, status, revision=revision, edits=[move])
    vic = people["vic"]["headers"]
    assert client.get(f"{DRAFTS}/{draft_id}/flow", headers=vic).status_code == 404
    answer = client.post("/api/studio/flow/check", json={"document": {}}, headers=vic)
    assert answer.status_code == 403
    assert client.get(f"{DRAFTS}/{draft_id}/flow").status_code == 401


# ---- registered strategies (REQ-FLOW-MIG-3) ----------------------------------------------------


def test_a_registered_strategy_is_read_and_never_written(alice, settings):
    draft_id = alice.draft()
    sid = alice.send("POST", f"{DRAFTS}/{draft_id}/register")["registered_strategy_id"]
    root = Path(settings.registry.artifacts_dir)

    def everything() -> tuple[Any, ...]:
        with SqliteState(settings.state.path) as state:
            rows = [
                [tuple(r) for r in state.sql(f"SELECT * FROM {t}")]
                for t in ("strategies", "status_changes")
            ]
        files = {
            str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*"))
            if p.is_file()
        }
        return rows, files

    before = everything()
    assert before[1]
    flow = alice.send("GET", f"/api/studio/strategies/{sid}/flow")
    assert flow["check"]["ready"] and flow["strategy_id"] == sid
    assert flow["check"]["rules"] == validate_spec(TREND).model_dump()
    alice.edit(draft_id, {"op": "set_fields", "id": "fast", "set": {"period": 9}})
    assert everything() == before
    again = alice.send("GET", f"/api/studio/strategies/{sid}/flow")
    assert again["document"] == flow["document"]


def test_a_strategy_that_is_not_rules_has_no_blocks(alice):
    assert alice.send("GET", "/api/studio/strategies/nope/flow", 404)
    body = alice.send("GET", "/api/studio/strategies/bah_shadow/flow", 422)
    assert "not made of rules" in body["detail"]


# ---- catalogue and check -----------------------------------------------------------------------


def test_the_catalogue_has_every_block_with_bounds_and_both_languages(alice):
    found = alice.send("GET", "/api/studio/blocks")
    blocks = {b["kind"]: b for b in found["blocks"]}
    assert set(blocks) == set(block_registry())
    period = blocks["measure.rsi"]["settings"][0]
    assert period["type"] == "whole" and (period["minimum"], period["maximum"]) == (2, 1000)
    assert period["default"] == 14 and period["label"]["el"]
    assert found["types"][0]["id"] == "names" and len(found["types"]) == 9
    assert found["limits"] == {"blocks": 100, "connections": 250, "bytes": 524288, "tries": 3}
    assert {b["question"] for b in found["blocks"]} == {q["id"] for q in found["questions"]}

    def texts(value: Any):
        if isinstance(value, dict):
            if set(value) == {"en", "el"}:
                yield value
            for v in value.values():
                yield from texts(v)
        elif isinstance(value, list):
            for v in value:
                yield from texts(v)

    both = list(texts(found))
    assert len(both) > 150 and all(t["en"] and t["el"] for t in both)


def test_the_catalogue_is_searched_in_both_languages(alice):
    for text in ("fallen", "RSI", "μεσος"):
        found = alice.send("GET", f"/api/studio/blocks?q={text}")
        assert found["blocks"], text
    assert found["questions"] and len(found["questions"]) < 5


def test_the_check_answers_everything_at_once_and_saves_nothing(alice, settings):
    assert alice.send("POST", "/api/studio/flow/check", document=dip())["ready"]
    document = dip()
    document["blocks"][1]["set"]["period"] = 0
    document["blocks"][2]["in"] = {"prices": "gone"}
    answer = alice.send("POST", "/api/studio/flow/check", document=document)
    assert {p["code"] for p in answer["problems"]} == {"bad_setting", "missing_block"}
    assert answer["rules"] is None and answer["meaning"] is None
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT COUNT(*) FROM strategy_drafts")[0][0] == 0


@pytest.mark.parametrize("depth", [70, 900, 100_000])
def test_a_hostile_document_never_breaks_the_server(alice, client, depth: int):
    deep = "[" * depth + "]" * depth
    start = '{"document":{"blocks":[{"id":"a","kind":"decide.when","set":{"all":'
    body = f"{start}{deep}}}}}]}}}}"
    headers = {**alice.headers, "Content-Type": "application/json"}
    resp = client.post("/api/studio/flow/check", content=body, headers=headers)
    assert resp.status_code in (200, 400, 422)
    if resp.status_code == 200:
        assert [p["code"] for p in resp.json()["problems"]] == ["too_deep"]


def test_every_flow_says_when_it_decides_and_when_it_trades(alice, settings):
    """REQ-FLOW-TIME-5: the words match how a test and the paper portfolios
    fill (`production.paper_fills`, next open by default)."""
    from stonks.strategies.flow.clock import clock_words

    draft_id = alice.draft()
    flow = alice.flow(draft_id)
    fills = settings.production.paper_fills
    assert flow["clock"] == clock_words("1d", fills).__dict__
    if fills == "next_open":
        assert flow["clock"]["en"] == "Decides after the close, trades at the next open."
    saved = alice.edit(draft_id, {"op": "set_interval", "interval": "1h"})
    assert saved["clock"]["en"].startswith("Decides when each candle closes")


def test_templates_open_over_the_api(alice):
    for template in TEMPLATES.values():
        assert alice.flow(alice.draft(spec=template.spec))["check"]["ready"]


def test_the_schema_lists_every_block(alice):
    text = json.dumps(alice.send("GET", "/api/studio/flow/schema"))
    assert set(re.findall(r'"const": "([a-z_]+(?:\.[a-z_]+)?)"', text)) >= set(block_registry())


# ---- the same routes as today's rule drafts (REQ-FLOW-TEST-2) --------------------


def test_a_strategy_made_of_blocks_tests_and_goes_on_trial_through_the_same_routes(alice, settings):
    rules_id = alice.draft(name="Still rules")
    blocks_id = alice.draft(name="Now blocks")
    alice.edit(blocks_id, {"op": "set_text", "description": "Made of blocks."})
    assert alice.send("GET", f"{DRAFTS}/{rules_id}")["format"] == "rules"
    assert alice.send("GET", f"{DRAFTS}/{blocks_id}")["format"] == "blocks"

    # The full backtest: the same job as a rule draft's, with the same trades.
    as_rules, as_blocks = alice.backtest(rules_id), alice.backtest(blocks_id)
    assert as_blocks["kind"] == as_rules["kind"]
    assert as_blocks["result"]["trades"] == as_rules["result"]["trades"]

    # The lab run: the same check of the hypothesis, then the same job.
    for draft_id in (rules_id, blocks_id):
        short = alice.client.post(
            f"{DRAFTS}/{draft_id}/lab-runs",
            json={**WINDOW, "hypothesis": "x"},
            headers=alice.headers,
        )
        assert short.status_code == 422, short.text
    why = "Slow money follows a move that fast money started."
    runs = [
        alice.send("POST", f"{DRAFTS}/{d}/lab-runs", 202, **WINDOW, budget=1, hypothesis=why)
        for d in (rules_id, blocks_id)
    ]
    assert runs[0]["kind"] == runs[1]["kind"]

    # Put on trial: the same registration, as a rule strategy with the same rules.
    stored = []
    for draft_id in (rules_id, blocks_id):
        sid = alice.send("POST", f"{DRAFTS}/{draft_id}/register")["registered_strategy_id"]
        assert alice.send("GET", f"/api/strategies/{sid}")["status"] == "shadow"
        with SqliteState(settings.state.path) as state:
            row = state.sql("SELECT class_path, params_json FROM strategies WHERE id = ?", [sid])
        stored.append((row[0]["class_path"], json.loads(row[0]["params_json"])["spec"]))
    assert stored[0][0] == stored[1][0] == RULE_STRATEGY_CLASS_PATH
    # and the versions of its blocks, which only a strategy made of blocks keeps
    words = {"name", "description", "hypothesis", "blocks", "off"}
    as_rules_spec, as_blocks_spec = (
        validate_spec(spec).model_dump(exclude=words) for _, spec in stored
    )
    assert as_blocks_spec == as_rules_spec


# ---- first use (REQ-FLOW-START-1, -2) -------------------------------------------


def test_the_first_visit_opens_buy_the_dip_once_as_a_private_draft(alice, client, people):
    first = alice.send("POST", "/api/studio/first-visit")
    draft = alice.send("GET", f"{DRAFTS}/{first['draft_id']}")
    assert draft["name"] == "Buy the dip in strong stocks"
    assert alice.flow(draft["id"])["check"]["ready"]
    # Private: another person does not find it.
    bob = _Caller(client, people["bob"]["headers"])
    bob.send("GET", f"{DRAFTS}/{draft['id']}", 404)
    # Later visits open the list.
    assert alice.send("POST", "/api/studio/first-visit") == {"draft_id": None}
    assert len(alice.send("GET", DRAFTS)["items"]) == 1


def test_a_person_who_already_has_drafts_opens_the_list(client, people):
    bob = _Caller(client, people["bob"]["headers"])
    bob.draft()
    assert bob.send("POST", "/api/studio/first-visit") == {"draft_id": None}
    vic = _Caller(client, people["vic"]["headers"])
    vic.send("POST", "/api/studio/first-visit", 403)


def test_templates_are_titled_by_idea_with_when_they_fail_in_both_languages(alice):
    templates = alice.send("GET", "/api/studio/templates")
    assert [t["name"]["en"] for t in templates] == [
        "Buy the dip in strong stocks",
        "Ride the trend",
        "Buy a new high",
        "Good companies at a fair price",
        "Move to the strongest each month",
        "Buy only in a rising market",
    ]
    for t in templates:
        assert all(t[k]["en"] and t[k]["el"] for k in ("name", "idea", "fails", "other_side"))
        assert alice.send("POST", "/api/studio/flow/check", document=_blocks_of(alice, t))["ready"]


def _blocks_of(alice: _Caller, template: dict[str, Any]) -> dict[str, Any]:
    draft_id = alice.draft(name=template["title"], spec=template["spec"])
    return alice.flow(draft_id)["document"]
