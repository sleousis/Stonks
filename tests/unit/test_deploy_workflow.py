"""The GitHub deploy workflow (roadmap 14.4): what it copies to the server
and what it must leave alone there."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).parents[2]
DEPLOY_WORKFLOW = ROOT / ".github" / "workflows" / "deploy.yml"


def _steps() -> list[dict]:
    workflow = yaml.safe_load(DEPLOY_WORKFLOW.read_text(encoding="utf-8"))
    return workflow["jobs"]["deploy"]["steps"]


def _rsync_command() -> str:
    runs = [step.get("run", "") for step in _steps()]
    found = [run for run in runs if "rsync" in run]
    assert len(found) == 1, "expected one rsync step"
    return " ".join(found[0].replace("\\\n", " ").split())


def test_the_copy_keeps_the_server_only_files():
    command = _rsync_command()
    assert "--delete" in command
    for kept in (".env", ".deployed-tag", ".previous-tag", "snapshots/"):
        assert f"--exclude {kept}" in command


def test_the_copy_never_deletes_the_ibkr_secret_files():
    """The IBKR credentials live only on the server (git ignores them), so
    ``rsync --delete`` would remove them on every deploy and the gateway
    profiles could no longer start."""
    command = _rsync_command()
    assert "--filter 'protect /ibkr/secrets/*'" in command


def test_the_copy_keeps_the_backup_env_on_the_server():
    """deploy/backup.env holds the restic and bucket secrets. It lives only
    on the server, so ``rsync --delete`` must leave it alone."""
    assert "--exclude backup.env" in _rsync_command()


def _jobs() -> dict:
    workflow = yaml.safe_load(DEPLOY_WORKFLOW.read_text(encoding="utf-8"))
    return workflow["jobs"]


def test_a_repo_without_a_deploy_host_skips_the_deploy():
    """The owner runs Stonks on his own PC, so the repo has no DEPLOY_*
    secrets. A release must stay green: a gate job reads the secret (jobs
    cannot test ``secrets`` in ``if``) and the deploy job runs only when the
    gate says a host is configured."""
    jobs = _jobs()
    gate = jobs["gate"]
    assert "environment" not in gate, "the gate must not open a deployment"
    gate_text = yaml.safe_dump(gate)
    assert "secrets.DEPLOY_HOST" in gate_text
    assert gate["outputs"]["configured"]

    deploy = jobs["deploy"]
    assert deploy["needs"] == "gate"
    assert "needs.gate.outputs.configured == 'true'" in deploy["if"]


def test_the_gate_skips_automatic_runs_and_fails_manual_ones():
    """Without a host an automatic run after a release ends with a notice,
    while a manual "Run workflow" still fails loudly."""
    run = " ".join(step.get("run", "") for step in _jobs()["gate"]["steps"])
    assert "::notice::" in run
    assert "workflow_dispatch" in run
    assert "exit 1" in run


def test_the_gate_keeps_release_candidates_out():
    condition = _jobs()["gate"]["if"]
    assert "workflow_dispatch" in condition
    assert "conclusion == 'success'" in condition
    assert "!contains(github.event.workflow_run.head_branch, '-')" in condition
