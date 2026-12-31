"""The app's side of automatic deploys (docs/design/auto-deploy.md section 8):
reading the deploy home the deployer writes, the DORA figures, the command
inbox and the running version. Every test names its requirement."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from stonks.app.deploys import (
    DeployHome,
    dora,
    notice_event,
    read_version,
    rollback_option,
)
from stonks.app.errors import ConflictError
from stonks.autodeploy.contract import (
    DeployNotice,
    HistoryRecord,
    ResumeItem,
    ResumeReport,
)

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _record(i: int, result: str, *, days_ago: float = 1, **extra) -> dict:
    ended = NOW - timedelta(days=days_ago)
    return {
        "id": f"d{i}",
        "sha": f"{i:07d}abcdef",
        "pr": 100 + i,
        "title": f"Change {i}",
        "trigger": "auto",
        "actor": None,
        "started_at": _iso(ended - timedelta(minutes=3)),
        "ended_at": _iso(ended),
        "duration_s": 180,
        "downtime_s": 30,
        "result": result,
        "reason": None,
        "backup_id": None,
        "migrations_applied": False,
        **extra,
    }


def _home(tmp_path: Path, **files) -> DeployHome:
    for name, value in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(value, list):
            path.write_text("".join(json.dumps(v) + "\n" for v in value), encoding="utf-8")
        else:
            path.write_text(json.dumps(value), encoding="utf-8")
    return DeployHome(tmp_path)


def test_history_is_newest_first_capped_and_skips_bad_lines(tmp_path):
    """REQ-OPS-CD-25, CD-26: the last 50 deploys; a torn line never breaks the view."""
    lines = [_record(i, "deployed", days_ago=100 - i) for i in range(60)]
    home = _home(tmp_path, **{"history.jsonl": lines})
    with (tmp_path / "history.jsonl").open("a", encoding="utf-8") as f:
        f.write('{"id": "torn", "sha": \n')
    history = home.history(limit=50)
    assert len(history) == 50
    assert history[0].id == "d59" and history[-1].id == "d10"
    assert all(isinstance(r, HistoryRecord) for r in history)


def test_missing_files_read_as_empty(tmp_path):
    """REQ-OPS-CD-26: a fresh deploy home shows first use, not an error."""
    home = DeployHome(tmp_path)
    assert home.history() == []
    assert home.state() is None
    assert home.current() is None and home.previous() is None
    assert home.commands() == []


def test_dora_over_the_last_30_days(tmp_path):
    """REQ-OPS-CD-38: frequency, lead time, change failure rate, time to restore."""
    merged = NOW - timedelta(days=3, minutes=20)
    records = [
        _record(1, "deployed", days_ago=40),  # outside the window
        _record(2, "deployed", days_ago=10, merged_at=_iso(NOW - timedelta(days=10, minutes=10))),
        _record(3, "rolled_back", days_ago=5),
        _record(4, "deployed", days_ago=5 - 1 / 24),  # restored an hour later
        _record(5, "deployed", days_ago=3, merged_at=_iso(merged)),
        _record(6, "superseded", days_ago=2),
        _record(7, "no_runtime_change", days_ago=2),
    ]
    figures = dora([HistoryRecord.model_validate(r) for r in records], now=NOW)
    assert figures.window_days == 30
    assert figures.deploys == 3
    assert figures.deploys_per_week == pytest.approx(3 / 30 * 7, abs=0.01)
    assert figures.change_failure_rate == pytest.approx(1 / 4)
    assert figures.time_to_restore_median_s == pytest.approx(3600, abs=1)
    # medians of 10 min and 20 min
    assert figures.lead_time_median_s == pytest.approx(15 * 60, abs=1)


def test_dora_with_no_deploys_has_no_rates():
    """REQ-OPS-CD-38: no division by zero on first use."""
    figures = dora([], now=NOW)
    assert figures.deploys == 0
    assert figures.change_failure_rate is None
    assert figures.lead_time_median_s is None
    assert figures.time_to_restore_median_s is None


def test_state_is_stale_when_the_deployer_stops_reporting(tmp_path):
    """Section 11, Deployer down: state.json older than the stale limit."""
    state = {
        "phase": "idle",
        "running": {"sha": "abc1234def", "since": _iso(NOW - timedelta(hours=2))},
        "blockers": [],
        "paused": None,
        "updated_at": _iso(NOW - timedelta(minutes=12)),
    }
    home = _home(tmp_path, **{"state.json": state})
    view = home.state()
    assert view is not None and view.phase == "idle"
    assert home.state_age_seconds(now=NOW) == pytest.approx(12 * 60)


def test_a_command_lands_in_the_inbox_atomically(tmp_path):
    """REQ-OPS-CD-26: each button drops one command file for the deployer."""
    home = DeployHome(tmp_path)
    command = home.write_command("pause", actor="user:ada", reason="family dinner demo", now=NOW)
    files = list((tmp_path / "control" / "inbox").iterdir())
    assert [f.name for f in files] == [f"{command.id}.json"]
    body = json.loads(files[0].read_text(encoding="utf-8"))
    assert {k: body[k] for k in ("id", "action", "actor", "reason", "force_jobs")} == {
        "id": command.id,
        "action": "pause",
        "actor": "user:ada",
        "reason": "family dinner demo",
        "force_jobs": False,
    }
    assert datetime.fromisoformat(body["at"].replace("Z", "+00:00")) == NOW
    assert not list((tmp_path / "control").glob("*.tmp"))
    assert [c.outcome for c in home.commands()] == ["pending"]


def test_done_commands_carry_their_outcome(tmp_path):
    """REQ-OPS-CD-32: a refused command shows why, from control/done."""
    home = DeployHome(tmp_path)
    command = home.write_command("deploy_now", actor="user:ada", reason="ship it", now=NOW)
    done = tmp_path / "control" / "done"
    done.mkdir(parents=True)
    (tmp_path / "control" / "inbox" / f"{command.id}.json").unlink()
    (done / f"{command.id}.json").write_text(
        json.dumps(
            {
                "id": command.id,
                "action": "deploy_now",
                "actor": "user:ada",
                "reason": "ship it",
                "force_jobs": False,
                "at": _iso(NOW),
                "outcome": "refused",
                "detail": "A deploy is running (step: swapping).",
                "done_at": _iso(NOW + timedelta(seconds=5)),
            }
        ),
        encoding="utf-8",
    )
    [seen] = home.commands()
    assert (seen.outcome, seen.detail) == ("refused", "A deploy is running (step: swapping).")


def test_rollback_only_without_a_migration_since_the_previous_release(tmp_path):
    """REQ-OPS-CD-27: roll back only when no migration ran since; else say restore."""
    previous = {"sha": "1111111aaa", "path": "x", "migrations": {"state": ["067_x"], "lake": []}}
    same = {"sha": "2222222bbb", "path": "y", "migrations": {"state": ["067"], "lake": []}}
    migrated = {"sha": "3333333ccc", "path": "z", "migrations": {"state": ["067_x", "068_drain"]}}
    home = _home(tmp_path, **{"previous.json": previous, "current.json": same})
    ok = rollback_option(home.current(), home.previous())
    assert ok.available and ok.target is not None and ok.target.sha == "1111111aaa"

    home = _home(tmp_path, **{"current.json": migrated})
    refused = rollback_option(home.current(), home.previous())
    assert not refused.available
    assert "restore" in refused.reason.lower() and "68" in refused.reason

    # after a rollback the previous release is the one it left (CD-27)
    back = HistoryRecord(
        id="rbk-1",
        sha="1111111aaa",
        from_sha="2222222bbb",
        started_at=NOW,
        ended_at=NOW,
        result="rolled_back",
        kind="rollback",
    )
    home = _home(tmp_path, **{"previous.json": same, "current.json": previous})
    left = rollback_option(home.current(), home.previous(), [back])
    assert not left.available and "last rollback" in left.reason

    nothing = rollback_option(home.current(), None)
    assert not nothing.available and "no previous" in nothing.reason.lower()

    # the dev checkout before the first deploy is the cutover's own rollback
    dev = {"sha": "devcheckout", "path": "C:/Git/Stonks", "migrations": {}}
    home = _home(tmp_path, **{"previous.json": dev})
    assert rollback_option(home.current(), home.previous()).available


def test_rollback_refused_while_a_deploy_runs(tmp_path):
    """REQ-OPS-CD-32: a manual action during a deploy is refused with the step."""
    home = _home(
        tmp_path,
        **{"state.json": {"phase": "swapping", "updated_at": _iso(NOW), "blockers": []}},
    )
    with pytest.raises(ConflictError, match="swapping"):
        home.check_idle_for("deploy_now")
    home.check_idle_for("pause")  # pause and resume are always taken


def test_version_from_a_release_file(tmp_path):
    """REQ-OPS-CD-26: the running version names its sha and PR."""
    (tmp_path / "RELEASE.json").write_text(
        json.dumps(
            {"sha": "abcdef1234567890", "pr": 112, "title": "Faster ticks", "built_at": _iso(NOW)}
        ),
        encoding="utf-8",
    )
    view = read_version(tmp_path)
    assert (view.source, view.sha, view.short_sha, view.pr) == (
        "release",
        "abcdef1234567890",
        "abcdef1",
        112,
    )
    assert view.title == "Faster ticks" and view.version


def test_version_from_a_git_checkout_and_a_worktree(tmp_path):
    """The dev checkout (today) reports its HEAD sha, also from a worktree."""
    repo = tmp_path / "repo"
    git = repo / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (git / "refs" / "heads" / "main").write_text("a" * 40 + "\n", encoding="utf-8")
    assert read_version(repo).sha == "a" * 40
    assert read_version(repo).source == "checkout"

    # packed ref, read through a worktree's .git file and commondir
    (git / "refs" / "heads" / "main").unlink()
    (git / "packed-refs").write_text(f"# pack\n{'b' * 40} refs/heads/main\n", encoding="utf-8")
    wt_git = git / "worktrees" / "wt"
    wt_git.mkdir(parents=True)
    (wt_git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (wt_git / "commondir").write_text("../..\n", encoding="utf-8")
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {wt_git}\n", encoding="utf-8")
    assert read_version(wt).sha == "b" * 40

    # detached HEAD
    (wt_git / "HEAD").write_text("c" * 40 + "\n", encoding="utf-8")
    assert read_version(wt).sha == "c" * 40


def test_version_without_release_or_git(tmp_path):
    view = read_version(tmp_path)
    assert (view.source, view.sha, view.short_sha) == ("unknown", None, None)


@pytest.mark.parametrize(
    ("kind", "level", "title"),
    [
        ("started", "info", "Updating Stonks to #112"),
        ("done", "info", "Stonks updated to #112"),
        ("deferred", "warning", "Update to #112 put off"),
        ("skipped", "warning", "Update to #112 skipped"),
        ("rolled_back", "warning", "Update to #112 rolled back"),
        ("failed", "error", "Update to #112 failed"),
        ("failed_down", "error", "Stonks is stopped after a failed update"),
        ("paused", "info", "Automatic updates paused"),
        ("resumed", "info", "Automatic updates resumed"),
        ("deployer_fallback", "warning", "The deployer went back to its previous copy"),
    ],
)
def test_notice_events_go_to_admins_once(kind, level, title):
    """REQ-OPS-CD-29: one deploy notice per (deploy, kind), to every admin."""
    event = notice_event(
        DeployNotice(
            deploy_id="d-1",
            kind=kind,
            sha="abcdef1234",
            pr=112,
            title="Faster ticks",
            reason="lab run 'Momentum' is running",
            text="deployer text",
        )
    )
    assert event.category == "deploy"
    assert event.audience.kind == "admins"
    assert (event.level, event.title) == (level, title)
    assert event.dedupe_key == f"deploy:d-1:{kind}"
    assert event.deep_link == "/ops/deploys"


def test_the_done_notice_lists_what_paused_and_resumed():
    """REQ-OPS-CD-58: the notice lists what was paused, what resumed, and what did not."""
    report = ResumeReport(
        drain_id="dr-1",
        complete=True,
        items=[
            ResumeItem(kind="backfill", label="backfill", paused_as="parked", outcome="resumed"),
            ResumeItem(
                kind="ingest",
                label="ingest of 812 tickers",
                paused_as="parked",
                outcome="not_resumed",
                reason="its settings are not valid in the new version",
            ),
        ],
    )
    event = notice_event(
        DeployNotice(
            deploy_id="d-2",
            kind="done",
            sha="abcdef1234",
            pr=112,
            title="Faster ticks",
            text="deployer text",
            resume=report,
        )
    )
    assert "Faster ticks" in event.body
    assert "Paused and resumed: backfill." in event.body
    assert "Did not resume: ingest of 812 tickers." in event.body


def test_a_critical_notice_is_urgent_and_falls_back_to_the_deployer_text():
    """REQ-OPS-CD-29: critical notices go out at high urgency."""
    event = notice_event(
        DeployNotice(deploy_id="d-3", kind="deferred", text="waiting for a lab run", critical=True)
    )
    assert event.urgency == "high"
    assert event.title == "Update to the new version put off"
    assert event.body == "Waiting for a lab run."
