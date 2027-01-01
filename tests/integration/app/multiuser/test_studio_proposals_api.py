"""Changes the assistant suggests and the trader accepts, and what the
assistant may never do to a strategy (REQ-FLOW-AI-1, -2, -5, -7)."""

from __future__ import annotations

import base64
import dataclasses

import pytest

from stonks.api.deps import current_principal
from stonks.app.errors import SaidError
from stonks.app.jobs import Job
from stonks.app.studio import studio_service
from stonks.app.studio_flow import FlowEditRequest
from stonks.auth import Permission, PermissionDenied, Principal, require
from stonks.store.state import SqliteState
from stonks.strategies.flow.edits import parse_edits
from tests.integration.app.multiuser.test_studio_files_api import WHY, _flow
from tests.integration.app.multiuser.test_studio_flow_api import DRAFTS, _Caller
from tests.integration.app.stepup import allow_step_up

PROPOSALS = "/api/studio/proposals"


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    key = base64.b64encode(b"k" * 32).decode()
    monkeypatch.setenv("STONKS_SECRET_KEYS", f"k1:{key}")


@pytest.fixture
def alice(client, people):
    allow_step_up(client.app)
    return _Caller(client, people["alice"]["headers"])


@pytest.fixture
def bob(client, people):
    allow_step_up(client.app)
    return _Caller(client, people["bob"]["headers"])


@pytest.fixture
def helper(client, people):
    """The assistant of Alice, over the same API."""

    class _Helper(_Caller):
        def send(self, method, path, status=200, **body):
            app = self.client.app
            mine = dataclasses.replace(_principal(people), via="assistant", mfa_fresh=False)
            before = dict(app.dependency_overrides)
            app.dependency_overrides[current_principal] = lambda: mine
            try:
                return super().send(method, path, status, **body)
            finally:
                app.dependency_overrides.clear()
                app.dependency_overrides.update(before)

    return _Helper(client, people["alice"]["headers"])


def _principal(people) -> Principal:
    from stonks.auth import ApiScope

    alice = people["alice"]
    return Principal(
        user_id=alice["id"],
        kind="human",
        role=alice["role"],
        scopes=frozenset({ApiScope.READ, ApiScope.TRADE, ApiScope.LAB}),
        via="session",
        mfa_fresh=True,
    )


def _adds(flow: dict) -> list[dict]:
    return [{"op": "add_block", "block": b} for b in flow["blocks"]]


def _idea(who, status: int = 201, **body) -> dict:
    said = {"said_back": "Buy when the 5 day average is above the 20 day average.", "name": "Trend"}
    edits = {} if "missing" in body else {"edits": _adds(_flow("UP.US"))}
    return who.send("POST", PROPOSALS, status, **(said | edits | body))


def _period(who, draft_id: str, value: int = 9, status: int = 201) -> dict:
    return who.send(
        "POST",
        PROPOSALS,
        status,
        draft_id=draft_id,
        revision=who.flow(draft_id)["revision"],
        said_back="A slower first average.",
        edits=[{"op": "set_fields", "id": "fast", "set": {"period": value}}],
    )


def _drafts(who) -> list[dict]:
    return who.send("GET", DRAFTS)["items"]


# ---- a new idea ----------------------------------------------------------------------


def test_a_new_idea_waits_until_the_person_accepts_it(alice, helper):
    made = _idea(helper, chosen=[{"block": "slow", "setting": "period"}, {"block": "nowhere"}])
    assert made["status"] == "open" and made["draft_id"] is None and made["check"]["ready"]
    assert made["before"]["blocks"] == [] and len(made["after"]["blocks"]) == 7
    assert made["after"]["name"] == "Trend"
    assert all(c["kind"] == "added" for c in made["changes"] if c["block"])
    assert [(c["block"], c["setting"]) for c in made["chosen"]] == [("slow", "period")]
    assert made["chosen"][0]["text"]["en"].endswith(": Length, 20")
    assert made["chosen"][0]["text"]["el"] != made["chosen"][0]["text"]["en"]
    assert _drafts(alice) == []

    said = alice.send("POST", f"{PROPOSALS}/{made['id']}/accept")
    assert said["created"] and said["flow"] is None
    flow = alice.flow(said["draft_id"])
    assert next(b["id"] for b in flow["document"]["blocks"]) == "names" and flow["check"]["ready"]
    after = alice.send("GET", f"{PROPOSALS}/{made['id']}")
    assert (after["status"], after["result_draft"]) == ("accepted", said["draft_id"])
    alice.send("POST", f"{PROPOSALS}/{made['id']}/accept", 409)
    assert len(_drafts(alice)) == 1


def test_the_edits_pass_the_same_checks_as_a_persons(helper, alice):
    draft_id = alice.draft(flow=_flow("UP.US"), spec={})
    bad = {"op": "connect", "to": "hold", "input": "buy", "from": "fast"}
    mine = alice.edit(draft_id, bad, status=422)
    theirs = helper.send(
        "POST",
        PROPOSALS,
        422,
        draft_id=draft_id,
        revision=alice.flow(draft_id)["revision"],
        said_back="x",
        edits=[bad],
    )
    assert theirs["errors"] == mine["errors"] and theirs["code"] == "flow_refused"


# ---- a change to a draft -------------------------------------------------------------


def test_a_change_lands_as_one_version_that_can_be_undone(alice, helper):
    draft_id = alice.draft(flow=_flow("UP.US"), spec={})
    before = alice.flow(draft_id)
    made = _period(helper, draft_id)
    assert alice.flow(draft_id) == before
    assert [c["block"] for c in made["changes"]] == ["fast"]
    assert [p["id"] for p in alice.send("GET", f"{PROPOSALS}?draft_id={draft_id}")["items"]] == [
        made["id"]
    ]

    said = alice.send("POST", f"{PROPOSALS}/{made['id']}/accept")
    fast = next(b for b in said["flow"]["document"]["blocks"] if b["id"] == "fast")
    assert fast["set"]["period"] == 9 and not said["created"]
    back = alice.edit(draft_id, *said["flow"]["undo"], revision=said["flow"]["revision"])
    assert back["document"] == before["document"]
    assert alice.send("GET", f"{PROPOSALS}?draft_id={draft_id}")["items"] == []


def test_a_change_made_on_an_older_version_is_not_accepted(alice, helper):
    draft_id = alice.draft(flow=_flow("UP.US"), spec={})
    made = _period(helper, draft_id)
    alice.edit(draft_id, {"op": "set_fields", "id": "slow", "set": {"period": 30}})
    assert alice.send("GET", f"{PROPOSALS}/{made['id']}")["out_of_date"]
    alice.send("POST", f"{PROPOSALS}/{made['id']}/accept", 409)
    # the no of the server leaves the question open, and the person may still say no
    assert alice.send("GET", f"{PROPOSALS}/{made['id']}")["status"] == "open"
    assert alice.send("POST", f"{PROPOSALS}/{made['id']}/reject")["status"] == "rejected"
    alice.send("POST", f"{PROPOSALS}/{made['id']}/reject", 409)


def test_a_newer_suggestion_takes_the_place_of_the_older(alice, helper):
    draft_id = alice.draft(flow=_flow("UP.US"), spec={})
    old, new = _period(helper, draft_id, 9), _period(helper, draft_id, 11)
    assert alice.send("GET", f"{PROPOSALS}/{old['id']}")["status"] == "replaced"
    assert [p["id"] for p in alice.send("GET", f"{PROPOSALS}?draft_id={draft_id}")["items"]] == [
        new["id"]
    ]
    alice.send("POST", f"{PROPOSALS}/{old['id']}/accept", 409)


def test_a_suggestion_that_changes_nothing_is_refused(alice, helper):
    draft_id = alice.draft(flow=_flow("UP.US"), spec={})
    assert "changes nothing" in _period(helper, draft_id, 5, status=422)["detail"]
    assert "changes nothing" in _idea(helper, 422, edits=[])["detail"]


def test_a_suggestion_is_its_persons_alone(alice, bob, helper, client, people):
    draft_id = alice.draft(flow=_flow("UP.US"), spec={})
    made = _period(helper, draft_id)
    ada = _Caller(client, people["ada"]["headers"])
    for who in (bob, ada):
        who.send("GET", f"{PROPOSALS}/{made['id']}", 404)
        who.send("POST", f"{PROPOSALS}/{made['id']}/accept", 404)
        who.send("POST", f"{PROPOSALS}/{made['id']}/reject", 404)
        said = {"said_back": "x", "edits": [{"op": "set_text", "name": "Mine now"}]}
        who.send("POST", PROPOSALS, 404, draft_id=draft_id, revision="1.0", **said)


# ---- what no block can do ------------------------------------------------------------


def test_what_is_missing_is_named_and_nothing_takes_its_place(alice, helper):
    made = _idea(helper, missing=["news", "the mood of the board"], name="News")
    assert made["missing"][0]["en"] == "News and what people write"
    assert made["missing"][0]["el"].startswith("Οι ειδήσεις")
    assert made["missing"][1]["en"] == "the mood of the board"
    assert made["changes"] == [] and made["after"]["blocks"] == []
    alice.send("POST", f"{PROPOSALS}/{made['id']}/accept", 422)
    assert _drafts(alice) == []
    both = _idea(helper, 422, missing=["news"], edits=_adds(_flow("UP.US")))
    assert "holds no edits" in both["detail"]


@pytest.mark.parametrize(
    "asked",
    [
        "Buy when the news about a company is good",
        "Αγόρασε όταν οι ειδήσεις για μια εταιρεία είναι καλές",
    ],
)
def test_the_persons_own_words_are_read_for_what_is_missing(helper, asked):
    refused = _idea(helper, 422, asked=asked)
    assert "News and what people write" in refused["detail"]
    assert "ειδήσεις" in refused["said"]["el"]
    _idea(helper, asked="Buy when the short average crosses above the long one")


def test_the_name_of_the_strategy_is_no_request(helper, alice):
    draft_id = alice.draft(name="Dividend growth", flow=_flow("UP.US"), spec={})
    body = {
        "draft_id": draft_id,
        "revision": alice.flow(draft_id)["revision"],
        "said_back": "A slower first average.",
        "edits": [{"op": "set_fields", "id": "fast", "set": {"period": 9}}],
    }
    asked = f"Change my strategy “Dividend growth” ({draft_id}): "
    refused = helper.send("POST", PROPOSALS, 422, **body, asked=asked + "buy before the dividend")
    assert "Dividends" in str(refused)
    helper.send("POST", PROPOSALS, 201, **body, asked=asked + "use 9 days")


def test_a_pair_that_sells_short_answers_a_wish_to_short(helper):
    names = {"id": "two", "kind": "names.typed", "set": {"tickers": ["UP.US", "DOWN.US"]}}
    blocks = [
        names,
        {"id": "pair", "kind": "decide.pairs", "set": {"also_short": True}, "in": {"names": "two"}},
    ]
    asked = "Buy whichever of UP and DOWN is cheaper and go short the other"
    _idea(helper, asked=asked, edits=[{"op": "add_block", "block": b} for b in blocks])
    del blocks[1]["set"]
    _idea(helper, 422, asked=asked, edits=[{"op": "add_block", "block": b} for b in blocks])


# ---- what the assistant never does ---------------------------------------------------


def test_the_assistant_changes_no_rules_itself(alice, helper):
    draft_id = alice.draft(flow=_flow("UP.US"), spec={})
    before = alice.flow(draft_id)
    edit = {"op": "set_fields", "id": "fast", "set": {"period": 9}}
    refused = helper.edit(draft_id, edit, status=422)
    assert "propose_flow_edits" in refused["detail"]
    helper.send("POST", DRAFTS, 422, name="Mine", flow=_flow("UP.US"))
    helper.send("PATCH", f"{DRAFTS}/{draft_id}", 422, spec={"name": "x"})
    helper.send("POST", f"{DRAFTS}/{draft_id}/revisions/1/restore", 422)
    helper.send("POST", f"{DRAFTS}/{draft_id}/practice-end", 422, day="2026-01-01")
    assert alice.flow(draft_id) == before


def test_the_assistant_answers_no_suggestion_itself(helper):
    made = _idea(helper)
    helper.send("POST", f"{PROPOSALS}/{made['id']}/accept", 403)
    helper.send("POST", f"{PROPOSALS}/{made['id']}/reject", 403)


def test_the_assistant_puts_nothing_on_trial_and_opens_no_lockbox(alice, helper, people):
    draft_id = alice.draft(flow=_flow("UP.US"), spec={})
    helper.send("POST", f"{DRAFTS}/{draft_id}/register", 403)
    helper.send("POST", f"{DRAFTS}/{draft_id}/lockbox", 403, revision=1, reason="because")
    run = {
        "universe": ["UP.US"],
        "start": "2025-11-01",
        "end": "2026-04-01",
        "hypothesis": WHY,
        "premortem": WHY,
    }
    helper.send("POST", f"{DRAFTS}/{draft_id}/lab-runs", 403, **run, register_if_passes=True)
    mine = dataclasses.replace(_principal(people), via="assistant")
    for never in (Permission.STRATEGY_TRIAL, Permission.LOCKBOX_OPEN, Permission.STRATEGY_GO_LIVE):
        with pytest.raises(PermissionDenied):
            require(mine, never)


def test_no_figure_of_a_final_check_reaches_the_assistant(client, alice, people, settings):
    services = client.app.state.services
    owner = _principal(people)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO jobs (id, kind, params_json, status, result_json, created_at, owner_id)"
            " VALUES ('job_final', 'studio_lockbox', '{}', 'succeeded',"
            " '{\"sharpe\": 1.7}', '2026-12-01T00:00:00+00:00', ?)",
            [owner.user_id],
        )
    helper = dataclasses.replace(owner, via="assistant")
    job: Job = services.jobs.get("job_final", owner)
    assert job.result == {"sharpe": 1.7}
    assert services.jobs.get("job_final", helper).result is None


def test_the_services_refuse_the_assistant_without_the_routes(client, alice, people):
    draft_id = alice.draft(flow=_flow("UP.US"), spec={})
    studio = studio_service(client.app.state.services)
    mine = dataclasses.replace(_principal(people), via="assistant")
    edits = parse_edits([{"op": "set_text", "name": "Other"}])
    revision = alice.flow(draft_id)["revision"]
    with pytest.raises(SaidError):
        studio.flow.edit(draft_id, FlowEditRequest(revision=revision, edits=edits), mine)


# ---- finding blocks ------------------------------------------------------------------


def test_blocks_are_found_for_each_part_of_an_idea(alice):
    path = "/api/studio/blocks/find?idea=50 day average&idea=good news&idea=μέσος όρος"
    found = alice.send("GET", path)
    assert "measure.sma" in found["ideas"][0]["kinds"]
    assert [m["id"] for m in found["ideas"][1]["missing"]] == ["news"]
    assert "measure.sma" in found["ideas"][2]["kinds"]
    sma = next(b for b in found["blocks"] if b["kind"] == "measure.sma")
    assert sma["set"]["period"]["minimum"] >= 1 and "measure.sma" in found["every_block"]
