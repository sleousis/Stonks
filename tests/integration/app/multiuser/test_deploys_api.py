"""The Deploys view and its commands over the API (REQ-OPS-CD-26 to CD-29,
CD-38, CD-39): admins only, every command audited, Roll back behind a fresh
second factor, the deployer's machine token confined to its own routes, and
the running version readable by everyone signed in."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import Role
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.conftest import bearer
from tests.integration.app.stepup import allow_step_up
from tests.integration.auth.helpers import add_user, session_principal

URL = "/api/deploys"


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


@pytest.fixture
def home(tmp_path, app):
    """A deploy home with a running release, a previous one and history."""
    root = tmp_path / "deploy-home"
    root.mkdir()
    now = datetime.now(UTC)
    migrations = {"state": ["067_open_signup"], "lake": []}
    (root / "current.json").write_text(
        json.dumps({"sha": "2222222bbbb", "path": "r2", "pr": 112, "migrations": migrations})
    )
    (root / "previous.json").write_text(
        json.dumps({"sha": "1111111aaaa", "path": "r1", "pr": 111, "migrations": migrations})
    )
    (root / "state.json").write_text(
        json.dumps(
            {
                "phase": "deferred",
                "target": {"sha": "3333333cccc", "pr": 113, "title": "New screen"},
                "blockers": [{"kind": "lab_run", "label": "lab run 'Momentum' is running"}],
                "paused": None,
                "updated_at": _iso(now),
            }
        )
    )
    (root / "history.jsonl").write_text(
        json.dumps(
            {
                "id": "d1",
                "sha": "2222222bbbb",
                "pr": 112,
                "title": "Faster ticks",
                "started_at": _iso(now - timedelta(hours=1, minutes=3)),
                "ended_at": _iso(now - timedelta(hours=1)),
                "duration_s": 180,
                "result": "deployed",
                "merged_at": _iso(now - timedelta(hours=1, minutes=12)),
            }
        )
        + "\n"
    )
    context = app.state.services.context
    context.base_settings.deploy.home = str(root)
    context.invalidate_settings()
    return root


def test_only_admins_see_the_deploys_view(client, people, home):
    """REQ-OPS-CD-26: the Deploys view is for admins only."""
    for name in ("alice", "vic"):
        assert client.get(URL, headers=people[name]["headers"]).status_code == 403
    got = client.get(URL, headers=people["ada"]["headers"])
    assert got.status_code == 200, got.text
    view = got.json()
    assert view["enabled"] is True and view["deployer_stale"] is False
    assert view["running"]["sha"] == "2222222bbbb"
    assert view["state"]["phase"] == "deferred"
    assert view["state"]["blockers"][0]["label"] == "lab run 'Momentum' is running"
    assert [r["id"] for r in view["history"]] == ["d1"]
    assert view["dora"]["deploys"] == 1
    assert view["dora"]["lead_time_median_s"] == pytest.approx(12 * 60, abs=2)
    assert view["rollback"]["available"] is True
    assert view["rollback"]["target"]["sha"] == "1111111aaaa"


def test_deploys_off_says_so(client, people):
    """REQ-OPS-CD-26: with no deploy home the view explains, never errors."""
    view = client.get(URL, headers=people["ada"]["headers"]).json()
    assert view["enabled"] is False
    assert "off" in view["note"].lower()
    refused = client.post(
        f"{URL}/commands",
        json={"action": "pause", "reason": "demo tonight"},
        headers=people["ada"]["headers"],
    )
    assert refused.status_code == 409


def test_pause_resume_and_deploy_now_drop_audited_commands(client, people, settings, home):
    """REQ-OPS-CD-26, CD-31: each button writes one inbox file and one audit row."""
    ada = people["ada"]["headers"]
    for action in ("pause", "resume", "deploy_now"):
        sent = client.post(
            f"{URL}/commands", json={"action": action, "reason": "for the demo"}, headers=ada
        )
        assert sent.status_code == 202, sent.text
        assert sent.json()["outcome"] == "pending"
    inbox = sorted((home / "control" / "inbox").glob("*.json"))
    assert sorted(json.loads(p.read_text())["action"] for p in inbox) == [
        "deploy_now",
        "pause",
        "resume",
    ]
    assert all(json.loads(p.read_text())["actor"].startswith("user:") for p in inbox)
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT action, details_json FROM audit_log WHERE target_kind = 'deploy' ORDER BY id"
        )
    assert [r["action"] for r in rows] == ["deploy.pause", "deploy.resume", "deploy.deploy_now"]
    assert json.loads(rows[0]["details_json"]) == {"reason": "for the demo"}
    listed = client.get(URL, headers=ada).json()["commands"]
    assert len(listed) == 3 and {c["outcome"] for c in listed} == {"pending"}
    # a trader may not, and a reason is required
    assert (
        client.post(
            f"{URL}/commands",
            json={"action": "pause", "reason": "nope"},
            headers=people["alice"]["headers"],
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{URL}/commands", json={"action": "pause", "reason": ""}, headers=ada
        ).status_code
        == 422
    )
    # rollback is its own route
    assert (
        client.post(
            f"{URL}/commands", json={"action": "rollback", "reason": "x" * 5}, headers=ada
        ).status_code
        == 422
    )


def test_deploy_now_is_refused_while_an_update_runs(client, people, home):
    """REQ-OPS-CD-32: a manual action during a deploy is refused with the step."""
    state = json.loads((home / "state.json").read_text())
    (home / "state.json").write_text(json.dumps({**state, "phase": "swapping"}))
    ada = people["ada"]["headers"]
    busy = client.post(
        f"{URL}/commands", json={"action": "deploy_now", "reason": "ship it"}, headers=ada
    )
    assert busy.status_code == 409 and "swapping" in busy.json()["detail"]
    view = client.get(URL, headers=ada).json()
    assert view["rollback"]["available"] is False


def test_rollback_needs_a_fresh_second_factor(app, client, people, settings, home):
    """REQ-OPS-CD-27: Roll back is admin only with 2FA, and audited."""
    ada = people["ada"]["headers"]
    body = {"reason": "the new screen is broken"}
    refused = client.post(f"{URL}/rollback", json=body, headers=ada)
    assert refused.status_code == 403 and refused.json()["code"] == "step_up_required"
    allow_step_up(app)
    assert (
        client.post(f"{URL}/rollback", json=body, headers=people["alice"]["headers"]).status_code
        == 403
    )
    ok = client.post(f"{URL}/rollback", json=body, headers=ada)
    assert ok.status_code == 202, ok.text
    [command] = list((home / "control" / "inbox").glob("*.json"))
    assert json.loads(command.read_text())["action"] == "rollback"
    with SqliteState(settings.state.path) as state:
        assert (
            state.sql("SELECT action FROM audit_log WHERE target_kind = 'deploy'")[0]["action"]
            == "deploy.rollback"
        )


def test_rollback_after_a_migration_explains_the_restore(app, client, people, home):
    """REQ-OPS-CD-27: no console rollback over a migration; the PC restore is named."""
    allow_step_up(app)
    current = json.loads((home / "current.json").read_text())
    current["migrations"] = {"state": ["067_open_signup", "068_drain"], "lake": []}
    (home / "current.json").write_text(json.dumps(current))
    ada = people["ada"]["headers"]
    view = client.get(URL, headers=ada).json()
    assert view["rollback"]["available"] is False
    assert "restore" in view["rollback"]["reason"].lower()
    refused = client.post(f"{URL}/rollback", json={"reason": "go back"}, headers=ada)
    assert refused.status_code == 409 and "68" in refused.json()["detail"]
    assert not (home / "control" / "inbox").exists()


def test_everyone_signed_in_reads_the_version(client, people):
    """The version in the console footer and on the Health page."""
    got = client.get(f"{URL}/version", headers=people["vic"]["headers"])
    assert got.status_code == 200, got.text
    view = got.json()
    assert view["version"] and view["source"] in ("release", "checkout", "unknown")
    if view["sha"]:
        assert view["short_sha"] == view["sha"][:7]
    assert client.get(f"{URL}/version").status_code == 401


def test_only_admins_read_the_data_folder(client, people, settings):
    """REQ-OPS-DEP-19: the data folder names a path on the server."""
    from pathlib import Path

    vic = client.get(f"{URL}/version", headers=people["vic"]["headers"]).json()
    assert vic["data_folder"] is None
    ada = client.get(f"{URL}/version", headers=people["ada"]["headers"]).json()
    assert ada["data_folder"] == str(Path(settings.lake.path).resolve().parent)


@pytest.fixture
def agent(settings, auth) -> dict[str, str]:
    uid = add_user(settings.state.path, "deployer@example.com", Role.ADMIN)
    return bearer(auth, uid, Role.ADMIN, ["deploy_agent"])


def test_the_deploy_token_is_confined_to_its_routes(client, people, agent, home):
    """Section 8: the machine token reaches the deploy agent routes and nothing else."""
    assert client.get("/api/deploy/roster", headers=agent).status_code == 200
    for method, path in (
        ("get", URL),
        ("get", "/api/portfolios"),
        ("get", "/api/settings/system"),
        ("post", f"{URL}/commands"),
    ):
        got = getattr(client, method)(path, headers=agent)
        assert got.status_code == 403, (path, got.status_code)
    # an admin's ordinary token can't post notices
    notice = {"deploy_id": "d9", "kind": "done", "pr": 112, "text": "done"}
    assert (
        client.post("/api/deploy/notice", json=notice, headers=people["ada"]["headers"]).status_code
        == 403
    )


def test_the_deployer_prepares_takes_and_confirms_a_backup(client, app, people, agent, settings):
    """REQ-OPS-CD-18: each answer says when the job last moved, and the
    verify answers from the check the backup job made."""
    for method, path in (("post", "/api/deploy/backup/prepare"), ("post", "/api/deploy/backup")):
        refused = getattr(client, method)(path, headers=people["alice"]["headers"])
        assert refused.status_code == 403
    for path, kind in (("/api/deploy/backup/prepare", "prepare"), ("/api/deploy/backup", "backup")):
        sent = client.post(path, headers=agent)
        assert sent.status_code == 202, sent.text
        job = sent.json()["id"]
        app.state.services.runner.wait(job, timeout=60)
        seen = client.get(f"/api/deploy/backup/{job}", headers=agent).json()
        assert seen["status"] == "succeeded", seen
        assert seen["progress_at"]
        assert bool(seen["backup_id"]) is (kind == "backup")
        checked = client.post(f"/api/deploy/backup/{job}/verify", headers=agent)
        if kind == "prepare":
            assert checked.status_code == 422  # no backup yet
    assert checked.json() == {"backup_id": seen["backup_id"], "ok": True, "problems": []}
    with SqliteState(settings.state.path) as state:
        [row] = state.sql("SELECT details_json FROM audit_log WHERE action = 'backup.verify'")
    assert json.loads(row["details_json"])["outcome"] == "succeeded"


def test_only_the_deploy_machine_token_reads_the_readiness(client, people, agent):
    """REQ-OPS-CD-9: blockers, sha and applied migrations from one endpoint,
    for the deployer's token alone. An admin may drain the app (app.restart)
    but not call this."""
    got = client.get("/api/deploy/readiness", headers=agent)
    assert got.status_code == 200, got.text
    body = got.json()
    assert {"sha", "blockers", "migrations"} <= body.keys()
    assert body["migrations"]["state"] and body["migrations"]["lake"]
    for name in ("ada", "alice", "vic"):
        refused = client.get("/api/deploy/readiness", headers=people[name]["headers"])
        assert refused.status_code == 403, name
    assert client.get("/api/deploy/readiness").status_code == 401
    assert client.get("/api/ops/drain", headers=people["ada"]["headers"]).status_code != 403


def test_an_admin_session_is_not_the_deploy_machine():
    """REQ-OPS-CD-9: an admin's browser session, and the shared API token,
    hold every scope, and still are not the machine token."""
    from stonks.auth import Permission
    from stonks.auth.policy import allowed
    from stonks.auth.principal import ROLE_SCOPES, Principal

    def admin(via, scopes):
        return Principal.create(
            user_id="u", kind="human", role=Role.ADMIN, scopes=scopes, mfa_fresh=True, via=via
        )

    every = ROLE_SCOPES[Role.ADMIN]
    assert not allowed(admin("session", every), Permission.DEPLOY_AGENT)
    assert not allowed(admin("legacy", every), Permission.DEPLOY_AGENT)
    assert not allowed(admin("token", ["read", "admin"]), Permission.DEPLOY_AGENT)
    assert allowed(admin("token", ["deploy_agent"]), Permission.DEPLOY_AGENT)


def test_a_restore_on_the_pc_reaches_the_audit_log_once(client, people, agent, settings):
    """REQ-OPS-CD-23: the command ran while the app was down."""
    record = {
        "id": "rst-20261213-101500-1111111",
        "action": "restore_rollback",
        "actor": "owner",
        "outcome": "succeeded",
        "reason": "bad migration",
        "backup_id": "state-dep-1",
        "sha": "1111111aaaa",
        "from_sha": "2222222bbbb",
        "at": "2026-12-13T10:20:00Z",
    }
    refused = client.post("/api/deploy/audit", json=record, headers=people["ada"]["headers"])
    assert refused.status_code == 403
    for expected in (True, False):
        got = client.post("/api/deploy/audit", json=record, headers=agent)
        assert got.status_code == 200, got.text
        assert got.json() == {"recorded": expected}
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT actor, target_id, details_json FROM audit_log"
            " WHERE action = 'deploy.restore_rollback'"
        )
    assert len(rows) == 1
    assert rows[0]["actor"] == "cli:owner" and rows[0]["target_id"] == record["id"]
    details = json.loads(rows[0]["details_json"])
    assert details["backup_id"] == "state-dep-1" and details["outcome"] == "succeeded"
    assert details["reason"] == "bad migration" and details["at"].startswith("2026-12-13T10:20")


def test_a_deploy_token_needs_an_admin(auth, settings):
    """Only an admin mints a deploy token (it can drain the app)."""
    from stonks.auth.errors import PermissionDenied

    uid = add_user(settings.state.path, "t@example.com", Role.TRADER)
    with pytest.raises(PermissionDenied):
        auth.create_token(session_principal(uid, Role.TRADER), name="d", scopes=["deploy_agent"])


def test_notices_go_to_admins_once_in_the_deploy_category(client, people, agent, settings):
    """REQ-OPS-CD-29: started, done, ... reach every admin once, as ``deploy``."""
    notice = {
        "deploy_id": "d-42",
        "kind": "done",
        "sha": "2222222bbbb",
        "pr": 112,
        "title": "Faster ticks",
        "text": "Stonks updated to #112",
        "resume": {
            "drain_id": "dr-1",
            "complete": True,
            "items": [
                {
                    "kind": "backfill",
                    "label": "backfill",
                    "paused_as": "parked",
                    "outcome": "resumed",
                }
            ],
        },
    }
    first = client.post("/api/deploy/notice", json=notice, headers=agent)
    assert first.status_code == 200, first.text
    assert first.json()["sent"] is True
    again = client.post("/api/deploy/notice", json=notice, headers=agent)
    assert again.json()["sent"] is False
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT user_id, title, message, category FROM alerts WHERE category = 'deploy'"
        )
    admin_ids = {people["ada"]["id"]}
    assert {r["user_id"] for r in rows} >= admin_ids
    assert people["alice"]["id"] not in {r["user_id"] for r in rows}
    assert rows[0]["title"] == "Stonks updated to #112"
    assert "Paused and resumed: backfill." in rows[0]["message"]
    feed = client.get("/api/alerts", headers=people["ada"]["headers"])
    assert feed.status_code == 200


def test_the_roster_lists_admins_linked_telegram_chats(client, people, agent, settings):
    """Section 8: the deployer caches admins' chats for app-down alerts, and
    an admin who turned Telegram off for deploy notices is left out."""
    now = _iso(datetime.now(UTC))
    with SqliteState(settings.state.path) as state:
        for uid, chat in ((people["ada"]["id"], "100"), (people["alice"]["id"], "200")):
            state.execute(
                "INSERT INTO telegram_links (chat_id, user_id, linked_at) VALUES (?, ?, ?)",
                [chat, uid, now],
            )
    got = client.get("/api/deploy/roster", headers=agent).json()
    assert [c["chat_id"] for c in got["admins"]] == ["100"]
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO notification_prefs (user_id, category, channel, enabled, updated_at)"
            " VALUES (?, 'deploy', 'telegram', 0, ?)",
            [people["ada"]["id"], now],
        )
    assert client.get("/api/deploy/roster", headers=agent).json()["admins"] == []


def test_health_warns_when_an_update_left_the_app_stopped(client, people, home):
    """REQ-OPS-CD-39: health warns on failed-down and a silent deployer."""
    old = _iso(datetime.now(UTC) - timedelta(minutes=40))
    (home / "state.json").write_text(
        json.dumps({"phase": "failed_down", "blockers": [], "updated_at": old})
    )
    # skipped for over a day
    record = {
        "id": "d2",
        "sha": "3333333cccc",
        "started_at": _iso(datetime.now(UTC) - timedelta(hours=30)),
        "ended_at": _iso(datetime.now(UTC) - timedelta(hours=30)),
        "result": "skipped",
        "reason": "check e2e failed on main",
    }
    with (home / "history.jsonl").open("a") as f:
        f.write(json.dumps(record) + "\n")
    report = client.get("/api/health/report", headers=people["ada"]["headers"]).json()
    [check] = [c for c in report["checks"] if c["name"] == "deploys"]
    assert check["ok"] is False and check["warning"] is True
    assert "stopped" in check["detail"] and "not reported" in check["detail"]
    assert "check e2e failed on main" in check["detail"]


def test_a_notice_the_deployer_sent_on_telegram_skips_telegram(app, client, agent, monkeypatch):
    """REQ-OPS-CD-29: each notice is delivered once; Telegram sent while the
    app was down is not sent again."""
    seen: list[bool] = []

    def fake(state, event, telegram_sent):
        seen.append(telegram_sent)

    monkeypatch.setattr("stonks.app.deploys._router_publish", fake)
    body = {"deploy_id": "d-7", "kind": "failed_down", "text": "stopped", "telegram_sent": True}
    assert client.post("/api/deploy/notice", json=body, headers=agent).status_code == 200
    assert seen == [True]


def test_only_an_admin_drains_past_hard_blockers(client, people, agent, settings):
    """REQ-OPS-DEP-17: an override needs an admin, never the deploy token."""
    body = {"origin": "deploy", "reason": "x", "override_reason": "fix shipped by hand"}
    denied = client.post("/api/ops/drain", json=body, headers=agent)
    assert denied.status_code == 403, denied.text
    ok = client.post("/api/ops/drain", json=body, headers=people["ada"]["headers"])
    assert ok.status_code == 200, ok.text
    client.post("/api/ops/drain/cancel", json={"reason": "done"}, headers=people["ada"]["headers"])


def test_everyone_signed_in_sees_the_update_banner_until_the_drain_lifts(client, people, agent):
    """REQ-OPS-CD-30: the deployer's banner reaches every signed-in person,
    moves the console's update topic, and goes when an update is put off."""
    viewer = people["vic"]["headers"]
    assert client.get("/api/deploys/banner", headers=viewer).json() is None
    before = app_versions(client)
    shown = client.post("/api/deploy/banner", json={"eta_seconds": 60}, headers=agent)
    assert shown.status_code == 200, shown.text
    banner = client.get("/api/deploys/banner", headers=viewer).json()
    assert banner is not None and banner["eta_seconds"] == 60
    assert app_versions(client)["update"] != before["update"]
    body = {"origin": "deploy", "reason": "deploy abc1234"}
    assert client.post("/api/ops/drain", json=body, headers=agent).status_code == 200
    cancelled = client.post("/api/ops/drain/cancel", json={"reason": "put off"}, headers=agent)
    assert cancelled.status_code == 200, cancelled.text
    assert client.get("/api/deploys/banner", headers=viewer).json() is None


def app_versions(client) -> dict[str, str]:
    from stonks.app.console_events import read_versions

    services = client.app.state.services
    with services.context.state() as state:
        return read_versions(state, update=services.deploys.banner_version())
