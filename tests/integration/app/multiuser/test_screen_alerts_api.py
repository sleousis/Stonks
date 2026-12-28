"""Screen alerts through the REST API (roadmap 23.17): alerts on your own
saved screens only, roles, validation, the operator run and the feed it
writes."""

from __future__ import annotations

import pytest

from stonks.app.screen_alerts import ScreenAlertService
from stonks.notify.router import NotificationRouter
from stonks.store.lake import DuckDBLake
from tests.fixtures.screener import seed_market

SPEC = {"filters": [{"metric": "price", "min": 19.5}]}


@pytest.fixture(autouse=True)
def _service(app, settings, seeded):
    services = app.state.services
    services.screen_alerts = ScreenAlertService(
        services.context,
        services.runner,
        publisher=lambda state: NotificationRouter(state, {}).publish,
    )
    with DuckDBLake(settings.lake.path) as lake:
        seed_market(lake)


def _screen(client, who, name="Pricey", spec=SPEC) -> str:
    made = client.post(
        "/api/screener/screens", json={"name": name, "spec": spec}, headers=who["headers"]
    )
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _evaluate(client, who, as_of: str) -> dict:
    """Run every due alert as the job and return its counts."""
    queued = client.post(
        "/api/screener/alerts/evaluate", json={"as_of": as_of}, headers=who["headers"]
    )
    assert queued.status_code == 202, queued.text
    assert queued.json()["kind"] == "screen_alerts_run"
    job = client.app.state.services.runner.wait(queued.json()["id"], timeout=60)
    assert job.status == "succeeded", job.error
    out = client.get(f"/api/screener/alerts/runs/{job.id}/result", headers=who["headers"])
    assert out.status_code == 200, out.text
    return out.json()


def test_turn_an_alert_on_change_it_and_off(client, people):
    alice = people["alice"]
    sid = _screen(client, alice)
    assert (
        client.get(f"/api/screener/screens/{sid}/alert", headers=alice["headers"]).status_code
        == 404
    )
    on = client.put(f"/api/screener/screens/{sid}/alert", json={}, headers=alice["headers"])
    assert on.status_code == 200, on.text
    assert on.json()["cadence"] == "daily" and on.json()["enabled"] and on.json()["matched"] == 0
    weekly = client.put(
        f"/api/screener/screens/{sid}/alert",
        json={"cadence": "weekly", "weekday": 4},
        headers=alice["headers"],
    )
    assert weekly.json()["weekday"] == 4
    listed = client.get("/api/screener/alerts", headers=alice["headers"]).json()
    assert [a["screen_name"] for a in listed["items"]] == ["Pricey"]
    gone = client.delete(f"/api/screener/screens/{sid}/alert", headers=alice["headers"])
    assert gone.status_code == 204
    assert client.get("/api/screener/alerts", headers=alice["headers"]).json()["total"] == 0
    # The screen itself stays.
    assert client.get(f"/api/screener/screens/{sid}", headers=alice["headers"]).status_code == 200


@pytest.mark.parametrize(
    "body",
    [{"cadence": "weekly"}, {"cadence": "daily", "weekday": 1}, {"weekday": 9}, {"x": 1}],
)
def test_bad_alerts_are_refused(client, people, body):
    alice = people["alice"]
    sid = _screen(client, alice)
    r = client.put(f"/api/screener/screens/{sid}/alert", json=body, headers=alice["headers"])
    assert r.status_code == 422


def test_alerts_are_private_and_viewers_only_read(client, people):
    alice, bob, vic, ada = (people[n] for n in ("alice", "bob", "vic", "ada"))
    sid = _screen(client, alice)
    client.put(f"/api/screener/screens/{sid}/alert", json={}, headers=alice["headers"])
    for who in (bob, ada):
        path = f"/api/screener/screens/{sid}/alert"
        assert client.get(path, headers=who["headers"]).status_code == 404
        assert client.put(path, json={}, headers=who["headers"]).status_code == 404
        assert client.delete(path, headers=who["headers"]).status_code == 404
        assert client.get("/api/screener/alerts", headers=who["headers"]).json()["total"] == 0
    assert client.get("/api/screener/alerts", headers=vic["headers"]).status_code == 200
    vic_path = "/api/screener/screens/scr_nope/alert"
    assert client.put(vic_path, json={}, headers=vic["headers"]).status_code == 403


def test_the_operator_run_sets_a_baseline_then_alerts_the_owner(client, people):
    alice, ada = people["alice"], people["ada"]
    sid = _screen(client, alice)
    client.put(f"/api/screener/screens/{sid}/alert", json={}, headers=alice["headers"])
    assert (
        client.post("/api/screener/alerts/evaluate", json={}, headers=alice["headers"]).status_code
        == 403
    )
    first = _evaluate(client, ada, "2024-02-01")
    assert first["baselines"] == 1 and first["fired"] == 0
    second = _evaluate(client, ada, "2024-12-31")
    assert second["fired"] == 1 and second["published"] == 1
    events = client.get("/api/screener/alerts/events", headers=alice["headers"]).json()
    assert events["total"] == 1
    assert events["items"][0]["tickers"] == ["AAA.US"]
    assert events["items"][0]["screen_name"] == "Pricey"
    assert client.get("/api/screener/alerts/events", headers=ada["headers"]).json()["total"] == 0
    feed = client.get("/api/notifications", headers=alice["headers"]).json()
    assert any("1 new name in Pricey" in n["title"] for n in feed["items"])
    alert = client.get(f"/api/screener/screens/{sid}/alert", headers=alice["headers"]).json()
    assert alert["last_as_of"] == "2024-12-31" and alert["matched"] == 2


def test_a_person_holds_at_most_the_cap(client, people, settings):
    alice, bob = people["alice"], people["bob"]
    settings.screener.max_alerts = 2
    sids = [_screen(client, alice, name=f"S{i}") for i in range(3)]

    def put(who, sid, body):
        return client.put(f"/api/screener/screens/{sid}/alert", json=body, headers=who["headers"])

    assert put(alice, sids[0], {}).status_code == 200
    # A switched off alert still counts: it is kept, with its matches.
    assert put(alice, sids[1], {"enabled": False}).status_code == 200
    over = put(alice, sids[2], {})
    assert over.status_code == 409
    assert "at most 2" in over.json()["detail"]
    # Changing one you have still works, and so does another person's first.
    assert put(alice, sids[1], {"enabled": True}).status_code == 200
    assert put(bob, _screen(client, bob), {}).status_code == 200
    # Room again after a delete.
    client.delete(f"/api/screener/screens/{sids[0]}/alert", headers=alice["headers"])
    assert put(alice, sids[2], {}).status_code == 200


def test_a_slow_screen_is_cut_off_and_the_others_still_run(client, people, monkeypatch, settings):
    """The real cut: the query is stopped on the lake, the error is on the
    slow alert only, and the next person's alert runs on the same lake."""
    from stonks.app import screen_alerts as module

    settings.screener.alert_seconds = 1.0
    alice, bob, ada = people["alice"], people["bob"], people["ada"]
    slow = _screen(client, alice, name="Slow", spec={**SPEC, "limit": 7})
    fast = _screen(client, bob, name="Fast")
    for who, sid in ((alice, slow), (bob, fast)):
        client.put(f"/api/screener/screens/{sid}/alert", json={}, headers=who["headers"])
    real = module.run_screen

    def run_screen(lake, spec, as_of, **kw):
        if spec.limit == 7:
            lake.con.execute(
                "SELECT count(*) FROM range(100000000) a, range(100000) b"
                " WHERE (a.range * b.range) % 7 = 3"
            ).fetchall()
        return real(lake, spec, as_of, **kw)

    monkeypatch.setattr(module, "run_screen", run_screen)
    out = _evaluate(client, ada, "2024-12-31")
    assert (out["ran"], out["failed"]) == (1, 1)
    bad = client.get(f"/api/screener/screens/{slow}/alert", headers=alice["headers"]).json()
    assert "took longer than 1 seconds" in bad["last_error"] and bad["last_as_of"] is None
    good = client.get(f"/api/screener/screens/{fast}/alert", headers=bob["headers"]).json()
    assert good["last_error"] is None and good["last_as_of"] == "2024-12-31"


def test_only_operators_read_a_run(client, people):
    path = "/api/screener/alerts/runs/nope/result"
    assert client.get(path, headers=people["alice"]["headers"]).status_code == 403
    assert client.get(path, headers=people["ada"]["headers"]).status_code == 404


def test_an_alert_reports_drop_outs_when_asked(client, people, settings):
    """REQ-UNIV-SALRT-6: off for a new alert, kept when only the cadence
    changes, and the names that left come with the event and the notice."""
    alice = people["alice"]
    sid = _screen(client, alice)
    url = f"/api/screener/screens/{sid}/alert"
    assert client.put(url, json={}, headers=alice["headers"]).json()["notify_dropped"] is False
    on = client.put(url, json={"notify_dropped": True}, headers=alice["headers"])
    assert on.json()["notify_dropped"] is True
    kept = client.put(url, json={"cadence": "daily"}, headers=alice["headers"])
    assert kept.json()["notify_dropped"] is True

    first = _evaluate(client, people["ada"], "2024-12-30")
    assert first["fired"] == 0
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute("UPDATE bars SET close = 1, adj_close = 1 WHERE ticker = 'BBB.US'")
    assert _evaluate(client, people["ada"], "2024-12-31")["fired"] == 1
    [event] = client.get("/api/screener/alerts/events", headers=alice["headers"]).json()["items"]
    assert (event["tickers"], event["dropped"]) == ([], ["BBB.US"])
    [notice] = client.get("/api/notifications", headers=alice["headers"]).json()["items"]
    assert notice["title"] == "1 name left Pricey"
    ref = notice["deep_link"].partition("?alert=")[2]
    trigger = client.get(f"/api/alert-triggers/{ref}", headers=alice["headers"]).json()
    assert (trigger["ticker"], trigger["title"]) == ("BBB.US", notice["title"])
    assert trigger["detail"].startswith("BBB.US no longer matches.")


def test_an_alert_shows_its_last_run_and_says_when_it_is_paused(client, people, settings):
    """REQ-UNIV-SALRT-9 and -10: the last run time and error on the alert,
    and an alert of a person who may no longer manage alerts stops and says so."""
    from stonks.store.state import SqliteState

    alice, ada = people["alice"], people["ada"]
    sid = _screen(client, alice)
    client.put(f"/api/screener/screens/{sid}/alert", json={}, headers=alice["headers"])
    path = f"/api/screener/screens/{sid}/alert"
    before = client.get(path, headers=alice["headers"]).json()
    assert before["last_run_at"] is None and before["paused"] is None
    _evaluate(client, ada, "2024-02-01")
    ran = client.get(path, headers=alice["headers"]).json()
    assert ran["last_run_at"] is not None and ran["failures"] == 0
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE users SET role = 'viewer' WHERE id = ?", [alice["id"]])
    out = _evaluate(client, ada, "2024-12-31")
    assert out["ran"] == 0 and out["alerts"] == 0
    paused = client.get(path, headers=alice["headers"]).json()
    assert "role" in paused["paused"] and paused["last_as_of"] == "2024-02-01"


def test_deleting_a_screen_deletes_its_alert_and_nobody_elses(client, people):
    """REQ-UNIV-SCR-26: the alert, its matches and its history go with the
    screen. Another person cannot delete it, and their alerts stay."""
    from stonks.store.state import SqliteState

    alice, bob, ada = people["alice"], people["bob"], people["ada"]
    mine = _screen(client, alice)
    theirs = _screen(client, bob)
    for who, sid in ((alice, mine), (bob, theirs)):
        client.put(f"/api/screener/screens/{sid}/alert", json={}, headers=who["headers"])
    _evaluate(client, ada, "2024-02-01")
    _evaluate(client, ada, "2024-12-31")
    assert client.delete(f"/api/screener/screens/{mine}", headers=bob["headers"]).status_code == 404
    assert client.delete(f"/api/screener/screens/{mine}", headers=alice["headers"]).status_code in (
        200,
        204,
    )
    assert client.get("/api/screener/alerts", headers=alice["headers"]).json()["total"] == 0
    assert client.get("/api/screener/alerts/events", headers=alice["headers"]).json()["total"] == 0
    assert client.get("/api/screener/alerts", headers=bob["headers"]).json()["total"] == 1
    assert client.get("/api/screener/alerts/events", headers=bob["headers"]).json()["total"] == 1
    path = client.app.state.services.context.settings.state.path
    with SqliteState(path) as state:
        left = state.sql("SELECT COUNT(*) FROM screen_alert_matches WHERE screen_id = ?", [mine])
    assert left[0][0] == 0
