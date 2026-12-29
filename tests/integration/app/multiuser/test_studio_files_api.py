"""A strategy as a file, private lists and who may see what (REQ-FLOW-SHARE-1,
-3, REQ-FLOW-HONEST-15, REQ-FLOW-SAFE-2, -3, -4), with two people."""

from __future__ import annotations

import base64
import copy
import json

import pytest

from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_studio_flow_api import DRAFTS, _Caller
from tests.integration.app.stepup import allow_step_up
from tests.integration.app.test_studio import TREND

IMPORTS = "/api/studio/imports"
WHY = "Slow investors chase a trend for weeks"


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    key = base64.b64encode(b"k" * 32).decode()
    monkeypatch.setenv("STONKS_SECRET_KEYS", f"k1:{key}")


@pytest.fixture
def alice(client, people):
    return _Caller(client, people["alice"]["headers"])


@pytest.fixture
def bob(client, people):
    return _Caller(client, people["bob"]["headers"])


def _flow(*tickers: str, universe: str | None = None) -> dict:
    names = (
        {"id": "names", "kind": "names.stored", "set": {"universe": universe}}
        if universe
        else {"id": "names", "kind": "names.typed", "set": {"tickers": list(tickers)}}
    )
    return {
        "format": "stonks.flow",
        "version": 1,
        "name": "Trend",
        "description": "my own thoughts",
        "hypothesis": WHY,
        "blocks": [
            names,
            {"id": "fast", "kind": "measure.sma", "set": {"period": 5}, "in": {"prices": "names"}},
            {"id": "slow", "kind": "measure.sma", "set": {"period": 20}, "in": {"prices": "names"}},
            {
                "id": "buy",
                "kind": "decide.when",
                "set": {"is": ["a", ">", "b"]},
                "in": {"a": "fast", "b": "slow"},
            },
            {
                "id": "hold",
                "kind": "decide.hold",
                "in": {"names": "names", "buy": "buy", "rank": "fast"},
            },
            {"id": "size", "kind": "size.equal", "in": {"picks": "hold"}},
            {"id": "out", "kind": "targets", "in": {"weights": "size"}},
        ],
    }


def _list(who: _Caller, uid: str = "mine") -> None:
    body = {"id": uid, "kind": "list", "name": "My picks", "spec": {"tickers": ["UP.US"]}}
    who.send("POST", "/api/universes", 201, **body)
    job = who.send("POST", f"/api/universes/{uid}/refresh", 202)
    who.client.app.state.services.runner.wait(job["id"], timeout=60)


def _audit(settings, action: str) -> list[dict]:
    with SqliteState(settings.state.path) as state:
        return [dict(r) for r in state.sql("SELECT * FROM audit_log WHERE action = ?", [action])]


# ---- files -----------------------------------------------------------------------


def test_the_dialog_lists_what_goes_along_and_notes_stay_home(alice, settings):
    draft = alice.draft(spec={}, flow=_flow("UP.US", "DOWN.US"))
    seen = alice.send("GET", f"{DRAFTS}/{draft}/export")
    assert seen["typed_names"] == ["UP.US", "DOWN.US"] and seen["private_lists"] == []
    assert (seen["notes"], seen["hypothesis"]) == ("my own thoughts", WHY)
    assert seen["signed"] and seen["n_checks"] == 0
    assert _audit(settings, "studio.draft.exported") == [], "looking is not exporting"

    file = alice.send("POST", f"{DRAFTS}/{draft}/export", notes=False)
    assert set(file) == {"format", "version", "document", "private_lists", "checks"}
    assert "my own thoughts" not in json.dumps(file) and WHY in json.dumps(file)
    with_notes = alice.send("POST", f"{DRAFTS}/{draft}/export", notes=True)
    assert with_notes["document"]["description"] == "my own thoughts"
    rows = _audit(settings, "studio.draft.exported")
    assert len(rows) == 2 and "UP.US" not in json.dumps(rows, default=str)


def test_your_own_file_goes_on_counting(alice):
    draft = alice.draft(spec={}, flow=_flow("UP.US", "DOWN.US"))
    alice.backtest(draft)
    file = alice.send("POST", f"{DRAFTS}/{draft}/export", notes=False)
    file |= {"result": {"sharpe": 9}, "checks_made": 0}  # nobody reads these
    back = alice.send("POST", IMPORTS, 201, file=file)
    assert not back["earlier_unknown"] and back["earlier_checks"] == 0
    assert back["draft_id"] != draft
    assert alice.send("GET", f"{DRAFTS}/{back['draft_id']}/checks")["n_checks"] == 1
    assert "sharpe" not in json.dumps(alice.flow(back["draft_id"]))


def test_another_persons_file_brings_its_count_and_a_changed_one_proves_nothing(alice, bob):
    draft = alice.draft(spec={}, flow=_flow("UP.US", "DOWN.US"))
    alice.backtest(draft)
    file = alice.send("POST", f"{DRAFTS}/{draft}/export", notes=False)

    theirs = bob.send("POST", IMPORTS, 201, file=file)
    assert (theirs["earlier_checks"], theirs["earlier_unknown"]) == (1, False)
    checks = bob.send("GET", f"{DRAFTS}/{theirs['draft_id']}/checks")
    assert checks["n_checks"] == 0 and checks["earlier_checks"] == 1
    # the luck bar counts them too
    bob.backtest(theirs["draft_id"])
    job = bob.send("GET", f"{DRAFTS}/{theirs['draft_id']}/jobs")["backtest"]["job"]
    result = bob.send("GET", f"/api/jobs/{job['id']}")["result"]
    assert result["checks"]["n_tries"] == 2

    other = copy.deepcopy(file)
    next(b for b in other["document"]["blocks"] if b["id"] == "fast")["set"]["period"] = 9
    changed = bob.send("POST", IMPORTS, 201, file=other)
    assert changed["earlier_unknown"] and changed["earlier_checks"] == 0
    unsigned = {**other, "checks": None}
    unsigned["document"]["blocks"][1]["set"]["period"] = 11
    assert bob.send("POST", IMPORTS, 201, file=unsigned)["earlier_unknown"]


@pytest.mark.parametrize(
    ("file", "said"),
    [
        ({"hello": 1}, "not a strategy file"),
        ({"format": "stonks.strategy", "version": 2, "document": {}}, "newer Stonks"),
        ({"format": "stonks.strategy", "version": 1, "document": {"blocks": [3]}}, ""),
        ({"format": "stonks.strategy", "version": 1, "document": {"x": "y" * 600_000}}, "too big"),
    ],
)
def test_a_file_that_is_no_strategy_is_refused_in_words(alice, file, said):
    body = alice.send("POST", IMPORTS, 422, file=file)
    assert said in body["detail"]
    assert alice.send("GET", DRAFTS)["total"] == 0


def test_a_loop_in_a_file_is_refused(alice):
    document = _flow("UP.US")
    document["blocks"][1]["in"] = {"prices": "slow"}
    document["blocks"][2]["in"] = {"prices": "fast"}
    file = {"format": "stonks.strategy", "version": 1, "document": document, "checks": "a.b.c"}
    alice.send("POST", IMPORTS, 422, file=file)


def test_a_private_list_goes_only_as_a_number(alice, bob):
    _list(alice)
    draft = alice.draft(spec={}, flow=_flow(universe="mine"))
    file = alice.send("POST", f"{DRAFTS}/{draft}/export", notes=False)
    text = json.dumps(file)
    assert "mine" not in text and "My picks" not in text and "UP.US" not in text
    assert file["private_lists"][0]["text"]["en"] == "private list, 1 names"
    back = bob.send("POST", IMPORTS, 201, file=file)
    assert [m["n_names"] for m in back["missing_lists"]] == [1]
    assert not bob.flow(back["draft_id"])["check"]["ready"], "it asks for a list first"


# ---- who may see what ----------------------------------------------------------------


def test_another_persons_draft_answers_nowhere(alice, bob):
    draft = alice.draft(spec={}, flow=_flow("UP.US"))
    for path in ("export", "lockbox", "upgrades", "compare?first=1&second=2", "revisions"):
        bob.send("GET", f"{DRAFTS}/{draft}/{path}", 404)
    bob.send("POST", f"{DRAFTS}/{draft}/export", 404, notes=False)


def test_a_list_you_may_not_see_answers_like_one_that_is_not_there(alice, bob):
    _list(alice)
    spec = copy.deepcopy(TREND) | {"universe": {"universe_id": "mine"}}
    for uid in ("mine", "nowhere"):
        flow = _flow(universe=uid)
        body = {"name": "x", "spec": {}, "flow": flow}
        answer = bob.send("POST", DRAFTS, 404, **body)
        assert answer["detail"].replace(uid, "?") == "no universe '?'"
        named = spec | {"universe": {"universe_id": uid}}
        bob.send("POST", DRAFTS, 404, name="x", spec=named)
        plain = bob.draft()
        bob.send("PATCH", f"{DRAFTS}/{plain}", 404, spec=named)
        file = {"format": "stonks.strategy", "version": 1, "document": flow}
        back = bob.send("POST", IMPORTS, 201, file=file)
        assert back["missing_lists"], "the list is taken out, whoever's it is"


def test_a_list_that_stopped_being_shared_cannot_come_back_from_a_version(alice, bob):
    _list(alice)
    alice.send("PUT", "/api/universes/mine/sharing", shared=True)
    draft = bob.draft(spec={}, flow=_flow(universe="mine"))
    bob.edit(draft, {"op": "set_fields", "id": "names", "set": {"universe": None}})
    alice.send("PUT", "/api/universes/mine/sharing", shared=False)
    bob.send("POST", f"{DRAFTS}/{draft}/revisions/1/restore", 404)


def test_only_its_owner_opens_a_list_to_everyone_and_only_after_a_yes(alice, bob, settings):
    _list(alice)
    draft = alice.draft(spec={}, flow=_flow(universe="mine"))
    check = alice.send("GET", f"{DRAFTS}/{draft}/trial-check")
    assert check["private_lists"] == [
        {"id": "mine", "name": "My picks", "n_names": 1, "yours": True}
    ]
    assert (check["notes"], check["hypothesis"]) == ("my own thoughts", WHY)
    refused = alice.send("POST", f"{DRAFTS}/{draft}/register", 422)
    assert refused["said"]["el"] and "Say yes" in refused["detail"]

    done = alice.send("POST", f"{DRAFTS}/{draft}/register", open_lists=["mine"])
    sid = done["registered_strategy_id"]
    (row,) = _audit(settings, "studio.draft.trial")
    assert json.loads(row["details_json"])["opened_lists"] == ["mine"]
    # nobody follows it yet, so it is still private. Then bob does.
    bob.send("GET", "/api/universes/mine", 404)
    bob.send("POST", "/api/subscriptions", 201, strategy_id=sid, mode="notify")
    bob.send("GET", "/api/universes/mine")


def test_a_guessed_id_opens_nothing(alice, bob, settings):
    """The rules of a strategy can carry any id. It publishes no list."""
    _list(alice)
    draft = bob.draft(spec={}, flow=_flow("UP.US"))
    sid = bob.send("POST", f"{DRAFTS}/{draft}/register")["registered_strategy_id"]
    with SqliteState(settings.state.path) as state:
        params = json.loads(
            state.sql("SELECT params_json FROM strategies WHERE id = ?", [sid])[0][0]
        )
        params["spec"]["universe"] = {"asset_classes": ["equity"], "universe_id": "mine"}
        state.execute(
            "UPDATE strategies SET params_json = ? WHERE id = ?",
            [json.dumps(params), sid],
        )
    bob.send("GET", "/api/universes/mine", 404)
    # and nobody can follow it, but the owner of the list
    bob.send("POST", "/api/subscriptions", 404, strategy_id=sid, mode="notify")
    alice.send("POST", "/api/subscriptions", 201, strategy_id=sid, mode="notify")
    bob.send("GET", "/api/universes/mine", 404)


def test_the_final_check_needs_a_person_in_a_browser(alice, app, settings):
    draft = alice.draft(spec={}, flow=_flow("UP.US"))
    body = {"revision": 1, "reason": "the last look"}
    alice.send("POST", f"{DRAFTS}/{draft}/lockbox", 403, **body)  # a token, so the assistant too
    allow_step_up(app)
    refused = alice.send("POST", f"{DRAFTS}/{draft}/lockbox", 422, **body)
    assert refused["said"]["el"]
