"""A strategy on a stored list, blocks that are off and the versions of its
blocks, through the Studio (REQ-FLOW-BLOCK-19, REQ-FLOW-TEST-5, -6,
REQ-FLOW-WIRE-6)."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from stonks.app.studio import DraftBacktestRequest, DraftCreate, studio_service
from stonks.app.studio_flow import FlowEditRequest
from stonks.app.universes import UniverseCreate
from tests.integration.app.conftest import AUTH
from tests.unit.flow.kit import block, dip

SPAN: dict[str, Any] = {"start": date(2025, 10, 6), "end": date(2026, 4, 1)}


@pytest.fixture
def studio(services):
    services.universes.create(
        UniverseCreate(id="mine", kind="list", spec={"tickers": ["UP.US", "DOWN.US"]})
    )
    services.universes.refresh("mine")
    return studio_service(services)


def _doc(**hold: Any) -> dict[str, Any]:
    doc = dip()
    doc["blocks"][0] = {"id": "names", "kind": "names.stored", "set": {"universe": "mine"}}
    doc["blocks"].insert(1, {"id": "calm", "kind": "decide.market"})
    block(doc, "hold")["in"]["market"] = "calm"
    block(doc, "hold")["set"] |= hold
    return doc


def _draft(studio, doc: dict[str, Any]):
    return studio.create_draft(DraftCreate(name="t", flow=doc))


def _edit(studio, draft_id: str, *edits: dict[str, Any]):
    now = studio.flow.get(draft_id)
    return studio.flow.edit(
        draft_id, FlowEditRequest.model_validate({"revision": now.revision, "edits": list(edits)})
    )


def test_a_test_reads_the_stored_list_without_naming_a_stock(services, studio):
    draft = _draft(studio, _doc())
    job = studio.submit_backtest(draft.id, DraftBacktestRequest(**SPAN))
    done = services.jobs.wait(job.id, timeout=120)
    assert done.status == "succeeded", done.error
    assert done.params.get("request", done.params)["universe_id"] == "mine"


def test_a_list_nobody_may_read_is_not_found(services, studio):
    from stonks.app.errors import NotFoundError

    doc = _doc()
    doc["blocks"][0]["set"]["universe"] = "nobodys"
    with pytest.raises(NotFoundError):
        _draft(studio, doc)
    draft = _draft(studio, _doc())
    with pytest.raises(NotFoundError):
        _edit(studio, draft.id, {"op": "set_fields", "id": "names", "set": {"universe": "nobodys"}})


def test_before_a_trial_it_says_the_list_and_what_is_off(studio):
    draft = _draft(studio, _doc())
    said = studio.trial_check(draft.id)
    assert (said.own_list, said.n_names, said.n_untraded, said.off) == ("mine", 2, 0, [])
    _edit(studio, draft.id, {"op": "set_off", "id": "calm", "off": True})
    assert [t.en for t in studio.trial_check(draft.id).off] == ["Market is calm"]


def test_a_strategy_of_hours_says_the_daily_run_is_slower(client, studio):
    doc = dip()
    doc["decides"] = {"interval": "1h"}
    draft = _draft(studio, doc)
    said = studio.trial_check(draft.id)
    assert said.slower is not None and "once a day" in said.slower.en
    warned = studio.flow.get(draft.id).check.problems
    fix = next(p for p in warned if p.code == "daily_run_is_slower").fix
    after = _edit(studio, draft.id, *fix.edits)
    assert after.check.problems == [] and studio.trial_check(draft.id).slower is None


def test_what_goes_on_trial_is_the_version_tested_with_its_blocks(services, client, studio):
    """The registered strategy keeps the rules, the block versions and what
    was off. A later edit of the draft changes none of it."""
    draft = _draft(studio, _doc())
    _edit(studio, draft.id, {"op": "set_off", "id": "calm", "off": True})
    tested = studio.flow.rules(draft.id).model_dump(mode="json")
    sid = studio.register_draft(draft.id).registered_strategy_id
    _edit(studio, draft.id, {"op": "set_fields", "id": "rsi", "set": {"period": 3}})
    with services.context.state() as state:
        row = state.sql("SELECT params_json FROM strategies WHERE id = ?", [sid])[0]
    spec = json.loads(row["params_json"])["spec"]
    assert spec == tested
    assert spec["off"] == ["decide.market"]
    assert spec["blocks"]["measure.rsi"] == 1 and "decide.market" not in spec["blocks"]
    notes = client.get("/api/subscriptions/notes", params={"strategy_id": sid}, headers=AUTH)
    assert [t["en"] for t in notes.json()["off"]] == ["Market is calm"]


def test_a_test_with_a_block_off_is_another_look(services, studio):
    draft = _draft(studio, _doc())
    for off in (False, True):
        _edit(studio, draft.id, {"op": "set_off", "id": "calm", "off": off})
        job = studio.submit_backtest(draft.id, DraftBacktestRequest(**SPAN))
        assert services.jobs.wait(job.id, timeout=120).status == "succeeded"
    assert studio.checks(draft.id).n_checks == 2
