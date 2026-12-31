"""Universe sharing in use, the delete guard and failed refreshes over the
REST API (REQ-DATA-UNI-11, REQ-UNIV-SET-23, -24, -25, REQ-UNIV-OPEN-7)."""

from __future__ import annotations

import json
from datetime import date

import pytest

from stonks.app.screen_alerts import ScreenAlertService
from stonks.app.universes import UNIVERSE_REFRESH_JOB
from stonks.store.state import SqliteState
from stonks.universes import UniverseStore

WINDOW = {"start": "2026-01-05", "end": "2026-03-31"}
HOLD = {
    "class_path": "stonks.strategies.examples.buy_and_hold:BuyAndHold",
    "params": {"ticker": "UP.US"},
}
WHY = "Names that rose keep rising, paid for by people who sell too early."


def _make(client, who, uid: str, spec: dict | None = None, kind: str = "list", **extra) -> None:
    body = {"id": uid, "kind": kind, "spec": spec or {"tickers": ["UP.US"]}, **extra}
    resp = client.post("/api/universes", json=body, headers=who["headers"])
    assert resp.status_code == 201, resp.text


def _refresh(client, who, uid: str) -> dict:
    job = client.post(f"/api/universes/{uid}/refresh", headers=who["headers"])
    assert job.status_code == 202, job.text
    runner = client.app.state.services.runner
    return runner.wait(job.json()["id"], timeout=60).model_dump(mode="json")


def _name_in(settings, strategy_id: str, universe_id: str) -> None:
    """Make a registered strategy's artifact name a stored universe."""
    meta = settings.registry.artifacts_dir / strategy_id / "meta.json"
    data = json.loads(meta.read_text(encoding="utf-8"))
    data["manifest"] = {"dataset": {"universe_id": universe_id}}
    meta.write_text(json.dumps(data), encoding="utf-8")


def _alert(client, who, name: str, universe_id: str) -> str:
    screen = client.post(
        "/api/screener/screens",
        json={"name": name, "spec": {"universe_id": universe_id}},
        headers=who["headers"],
    )
    assert screen.status_code == 201, screen.text
    sid = screen.json()["id"]
    on = client.put(
        f"/api/screener/screens/{sid}/alert", json={"cadence": "daily"}, headers=who["headers"]
    )
    assert on.status_code == 200, on.text
    return sid


# ---- readable while something running names it ---------------------------------


def test_an_active_strategys_universe_is_readable_and_stays_the_owners(client, people, settings):
    alice, bob = people["alice"], people["bob"]
    _make(client, alice, "mine")
    assert client.get("/api/universes/mine", headers=bob["headers"]).status_code == 404
    _name_in(settings, "bah_active", "mine")
    view = client.get("/api/universes/mine", headers=bob["headers"])
    assert view.status_code == 200, view.text
    assert view.json()["open_to_all"] is True and view.json()["shared"] is False
    listed = client.get("/api/universes", headers=bob["headers"]).json()["items"]
    assert "mine" in [u["id"] for u in listed]
    change = {"kind": "list", "spec": {"tickers": ["DOWN.US"]}}
    assert client.put("/api/universes/mine", json=change, headers=bob["headers"]).status_code == 403


def test_a_subscription_opens_the_universe_of_a_strategy_on_trial(client, people, settings):
    alice, bob = people["alice"], people["bob"]
    _make(client, alice, "mine")
    _name_in(settings, "bah_shadow", "mine")
    assert client.get("/api/universes/mine", headers=bob["headers"]).status_code == 404
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, mode, enabled, created_at,"
            " updated_at) VALUES ('sub_t', ?, 'bah_shadow', 'notify', 1, '2026-01-01', '2026-01-01')",
            [alice["id"]],
        )
    assert client.get("/api/universes/mine", headers=bob["headers"]).status_code == 200
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE subscriptions SET enabled = 0 WHERE id = 'sub_t'")
    assert client.get("/api/universes/mine", headers=bob["headers"]).status_code == 404


# ---- no back door to a private universe -----------------------------------------


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/lab/backtests", {"strategy": HOLD, **WINDOW}),
        ("/api/lab/runs", {"strategy": HOLD, **WINDOW}),
        ("/api/lab/sweeps", {"hypothesis": WHY, "premortem": WHY, **WINDOW}),
        ("/api/factors/values", {"factor": "KMID", "as_of": "2026-03-31"}),
        ("/api/factors/tearsheets", {"factor": "KMID", **WINDOW}),
    ],
)
def test_research_on_a_private_universe_is_refused_like_a_missing_one(client, people, path, body):
    alice, bob = people["alice"], people["bob"]
    _make(client, alice, "mine")
    _refresh(client, alice, "mine")
    hidden = client.post(path, json=body | {"universe_id": "mine"}, headers=bob["headers"])
    missing = client.post(path, json=body | {"universe_id": "nope"}, headers=bob["headers"])
    assert hidden.status_code == 404, hidden.text
    if missing.status_code == 404:  # same words, so the answer tells nothing
        assert hidden.json()["detail"].replace("mine", "nope") == missing.json()["detail"]
    own = client.post(path, json=body | {"universe_id": "mine"}, headers=alice["headers"])
    assert own.status_code in (200, 202), own.text


def test_screens_and_rules_cannot_start_from_a_private_universe(client, people):
    alice, bob = people["alice"], people["bob"]
    _make(client, alice, "mine")
    _refresh(client, alice, "mine")
    spec = {"universe_id": "mine"}
    for path in ("/api/screener/run", "/api/screener/size", "/api/screener/jobs"):
        hidden = client.post(path, json={"spec": spec}, headers=bob["headers"])
        assert hidden.status_code == 404, (path, hidden.text)
        missing = client.post(path, json={"spec": {"universe_id": "nope"}}, headers=bob["headers"])
        assert hidden.json()["detail"].replace("mine", "nope") == missing.json()["detail"]
        assert client.post(path, json={"spec": spec}, headers=alice["headers"]).status_code < 300
    copy = {"universe_id": "copy", "spec": spec, "refresh": False}
    for mode in ("rule", "snapshot"):
        resp = client.post(
            "/api/screener/universes", json=copy | {"mode": mode}, headers=bob["headers"]
        )
        assert resp.status_code == 404, resp.text
    rule = {"id": "copy", "kind": "rule", "spec": {**spec, "start": "2026-01-05"}}
    assert client.post("/api/universes", json=rule, headers=bob["headers"]).status_code == 404
    _make(client, bob, "bobs")
    change = {"kind": "rule", "spec": rule["spec"]}
    assert client.put("/api/universes/bobs", json=change, headers=bob["headers"]).status_code == 404


def test_a_rule_stops_refreshing_once_its_base_is_private_again(client, people):
    alice, bob = people["alice"], people["bob"]
    _make(client, alice, "base")
    _refresh(client, alice, "base")
    share = "/api/universes/base/sharing"
    client.put(share, json={"shared": True}, headers=alice["headers"])
    rule = {"universe_id": "base", "start": "2026-01-05"}
    _make(client, bob, "derived", rule, kind="rule")
    assert _refresh(client, bob, "derived")["status"] == "succeeded"
    sid = _alert(client, bob, "From base", "base")
    client.put(share, json={"shared": False}, headers=alice["headers"])

    # Asking for it is refused as if the base did not exist (REQ-QUAL-OPEN-18)
    refused = client.post("/api/universes/derived/refresh", headers=bob["headers"])
    assert refused.status_code == 404 and refused.json()["detail"] == "no universe 'base'"
    # and a refresh nobody asked for, like the scheduled one, fails and says why
    runner = client.app.state.services.runner
    params = {"universe_id": "derived", "actor": "system"}
    job = runner.submit(UNIVERSE_REFRESH_JOB, params, owner_id=bob["id"])
    assert runner.wait(job.id, timeout=60).model_dump(mode="json")["status"] == "failed"
    view = client.get("/api/universes/derived", headers=bob["headers"]).json()
    assert "cannot read" in view["refresh_error"] and view["refreshed_at"] is not None
    # and so does the scheduled screen alert
    ScreenAlertService(client.app.state.services.context).evaluate(as_of=date(2026, 3, 31))
    alert = client.get(f"/api/screener/screens/{sid}/alert", headers=bob["headers"]).json()
    assert alert["last_error"] == "no universe 'base'" and alert["matched"] == 0


def test_the_shared_trial_ledger_hides_a_private_universes_id(client, people, settings):
    alice, bob = people["alice"], people["bob"]
    _make(client, alice, "mine")
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO lab_runs (id, strategy_class, dataset_json, started_at)"
            " VALUES ('run_a', 'x:Y', ?, '2026-03-01T00:00:00+00:00')",
            [json.dumps({"universe_id": "mine", "universe": ["UP.US"]})],
        )
    from stonks.accounts import Role
    from stonks.app.trial_ledger import TrialLedgerService
    from tests.integration.auth.helpers import session_principal

    service = TrialLedgerService(client.app.state.services.context)

    def seen(who) -> list[str | None]:
        principal = session_principal(who["id"], Role.TRADER)
        page = service.runs(principal, limit=50, offset=0)
        return [r.universe_id for r in page.items if r.id == "run_a"]

    assert seen(alice) == ["mine"]
    assert seen(bob) == [None]


def test_the_chat_picker_offers_only_universes_the_person_may_read(client, people):
    from stonks.accounts import Role
    from tests.integration.auth.helpers import session_principal

    _make(client, people["alice"], "mine", name="Alice names")
    chat = client.app.state.services.assistant_chat

    def found(who) -> list[str]:
        page = chat.mentions(session_principal(who["id"], Role.TRADER), "mine", ["universe"])
        return [i.id for i in page.items]

    assert found(people["alice"]) == ["mine"]
    assert found(people["bob"]) == []


def test_the_chat_picker_finds_a_greek_name_typed_without_accents(client, people):
    from stonks.accounts import Role
    from tests.integration.auth.helpers import session_principal

    alice = people["alice"]
    _make(client, alice, "greek", name="Μετοχές με μέρισμα")
    chat = client.app.state.services.assistant_chat
    principal = session_principal(alice["id"], Role.TRADER)
    made = client.post("/api/portfolios", json={"name": "Αποταμιεύσεις"}, headers=alice["headers"])
    assert made.status_code in (200, 201), made.text
    assert [i.id for i in chat.mentions(principal, "ΜΕΡΙΣΜΑ", ["universe"]).items] == ["greek"]
    found = chat.mentions(principal, "αποταμιευσεισ", ["portfolio"]).items
    assert {i.label for i in found} == {"Αποταμιεύσεις"}


# ---- deleting a universe in use ---------------------------------------------------


def test_a_delete_lists_everything_that_uses_the_universe(client, people, settings):
    alice, ada = people["alice"], people["ada"]
    _make(client, ada, "used")
    _refresh(client, ada, "used")
    client.put("/api/universes/used/sharing", json={"shared": True}, headers=ada["headers"])
    settings.production.universe = "used"
    _name_in(settings, "bah_active", "used")
    _name_in(settings, "bah_shadow", "used")
    _make(client, alice, "derived", {"universe_id": "used", "start": "2026-01-05"}, kind="rule")
    own = _alert(client, ada, "Ada screen", "used")
    _alert(client, alice, "Alice secret screen", "used")

    resp = client.delete("/api/universes/used?reason=tidy", headers=ada["headers"])
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "universe_in_use"
    users = [(u["kind"], u.get("id")) for u in body["used_by"]]
    assert users[0] == ("production", "production.universe")
    assert sorted(users[1:3]) == [("strategy", "bah_active"), ("strategy", "bah_shadow")]
    assert users[3] == ("universe", "derived")
    assert set(users[4:]) == {("screen_alert", own), ("screen_alert", None)} and len(users) == 6
    # another person's screen is private, from admins too
    assert "Alice secret screen" not in resp.text
    for words in ("the daily trading run", "strategy bah_active (active)", "rule universe derived"):
        assert words in body["detail"]
    # nothing was removed: the tick still has its members
    members = client.get("/api/universes/used/members", headers=ada["headers"]).json()
    assert members["tickers"] == ["UP.US"]


def test_a_universe_is_deleted_once_nothing_uses_it(client, people):
    ada = people["ada"]
    _make(client, ada, "base")
    _refresh(client, ada, "base")
    _make(client, ada, "derived", {"universe_id": "base", "start": "2026-01-05"}, kind="rule")
    refused = client.delete("/api/universes/base", headers=ada["headers"])
    assert refused.status_code == 409 and "derived" in refused.json()["detail"]
    assert client.delete("/api/universes/derived", headers=ada["headers"]).status_code == 204
    assert client.delete("/api/universes/base", headers=ada["headers"]).status_code == 204


# ---- a refresh that fails or is cancelled ---------------------------------------------


def test_a_failed_refresh_shows_the_last_good_one_and_why(client, people, monkeypatch):
    alice = people["alice"]
    _make(client, alice, "mine")
    assert _refresh(client, alice, "mine")["status"] == "succeeded"
    good = client.get("/api/universes/mine", headers=alice["headers"]).json()
    assert good["refresh_failed_at"] is None and good["refresh_error"] is None
    change = {"kind": "list", "spec": {"tickers": ["DOWN.US"]}}
    client.put("/api/universes/mine", json=change, headers=alice["headers"])

    def broken(self, universe_id, count):
        raise RuntimeError("IO Error: raw words")

    with monkeypatch.context() as m:
        m.setattr(UniverseStore, "mark_refreshed", broken)
        assert _refresh(client, alice, "mine")["status"] == "failed"
    for view in (
        client.get("/api/universes/mine", headers=alice["headers"]).json(),
        client.get("/api/universes", headers=alice["headers"]).json()["items"][0],
    ):
        assert view["refreshed_at"] == good["refreshed_at"] and view["member_count"] == 1
        assert view["refresh_failed_at"] is not None
        assert "raw words" not in view["refresh_error"]
    members = client.get("/api/universes/mine/members", headers=alice["headers"]).json()
    assert members["tickers"] == ["UP.US"]

    assert _refresh(client, alice, "mine")["status"] == "succeeded"
    again = client.get("/api/universes/mine", headers=alice["headers"]).json()
    assert again["refresh_error"] is None


def test_a_cancelled_refresh_changes_nothing(client, people):
    """A waiting refresh can be cancelled, and the members stay as they were."""
    import threading

    alice = people["alice"]
    _make(client, alice, "mine")
    assert _refresh(client, alice, "mine")["status"] == "succeeded"
    before = client.get("/api/universes/mine", headers=alice["headers"]).json()
    change = {"kind": "list", "spec": {"tickers": ["DOWN.US"]}}
    client.put("/api/universes/mine", json=change, headers=alice["headers"])

    runner = client.app.state.services.runner
    busy, release = threading.Event(), threading.Event()

    def hold() -> None:
        busy.set()
        release.wait(30)

    holder = threading.Thread(target=lambda: runner.run_in_lane("lake_write", hold))
    holder.start()
    try:
        assert busy.wait(30)
        job = client.post("/api/universes/mine/refresh", headers=alice["headers"]).json()
        cancelled = client.post(f"/api/jobs/{job['id']}/cancel", headers=alice["headers"])
        assert cancelled.status_code == 200, cancelled.text
    finally:
        release.set()
        holder.join(30)
    assert runner.wait(job["id"], timeout=30).status == "cancelled"
    after = client.get("/api/universes/mine", headers=alice["headers"]).json()
    assert after["refreshed_at"] == before["refreshed_at"] and after["refresh_error"] is None
    members = client.get("/api/universes/mine/members", headers=alice["headers"]).json()
    assert members["tickers"] == ["UP.US"]


def test_a_csv_with_markup_is_refused_in_plain_words(client, people):
    body = {"id": "bad", "kind": "list", "csv": "ticker\nUP.US\n<img src=x onerror=alert(1)>\n"}
    resp = client.post("/api/universes", json=body, headers=people["alice"]["headers"])
    assert resp.status_code == 422 and "is not a ticker" in resp.text
    long = {"id": "bad", "kind": "list", "name": "x" * 201, "spec": {"tickers": ["UP.US"]}}
    resp = client.post("/api/universes", json=long, headers=people["alice"]["headers"])
    assert resp.status_code == 422
