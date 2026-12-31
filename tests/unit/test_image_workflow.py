"""Main-branch images for the home PC (containers plan, lane F).

Every green push to main publishes ``ghcr.io/<repo>:sha-<full sha>`` for
amd64, the exact bytes the smoke test ran, with a provenance attestation.
The pull deployer resolves that tag and pulls by digest.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
IMAGES = ROOT / ".github" / "workflows" / "images.yml"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SMOKE = ROOT / "deploy" / "scripts" / "image-smoke.sh"


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _on(workflow: dict) -> dict:
    # PyYAML reads the bare key ``on`` as True.
    return workflow.get("on") or workflow.get(True)


def _steps(job: dict) -> list[dict]:
    return job["steps"]


def _run_text(job: dict) -> str:
    return "\n".join(step.get("run", "") for step in _steps(job))


def _publish_job() -> dict:
    return _load(IMAGES)["jobs"]["publish"]


def test_images_follow_a_green_ci_run_on_main_only():
    """An image is built only after CI passed for a push to main, never for a
    pull request whose branch happens to be called main (forks)."""
    on = _on(_load(IMAGES))
    run = on["workflow_run"]
    assert run["workflows"] == ["CI"]
    assert run["types"] == ["completed"]
    assert run["branches"] == ["main"]
    condition = _publish_job()["if"]
    assert "conclusion == 'success'" in condition
    assert "event == 'push'" in condition
    assert "head_repository.full_name == github.repository" in condition


def test_images_build_the_ci_commit_for_amd64_with_a_full_sha_tag():
    job = _publish_job()
    assert job["env"]["SHA"].startswith("${{ github.event.workflow_run.head_sha")
    move = next(s for s in _steps(job) if "git checkout" in s.get("run", ""))
    assert 'git checkout --detach "$SHA"' in move["run"]
    build = next(s for s in _steps(job) if "docker/build-push-action" in s.get("uses", ""))
    assert build["with"]["platforms"] == "linux/amd64"
    assert build["with"]["load"] is True
    assert build["with"]["push"] is False
    assert "STONKS_GIT_SHA=" in build["with"]["build-args"]
    assert "sha-${SHA}" in _run_text(job) or "sha-${{" in _run_text(job)


def test_only_a_commit_on_main_is_built():
    """The job checks out main, and git confirms that the CI commit is part
    of it before one file of that commit is used."""
    steps = _steps(_publish_job())
    checkout = steps[0]
    assert checkout["uses"].startswith("actions/checkout")
    assert checkout["with"]["ref"] == "refs/heads/main"
    assert checkout["with"]["fetch-depth"] == 0
    guard = steps[1]["run"]
    assert guard.index("merge-base --is-ancestor") < guard.index("exit 1")
    assert guard.index("exit 1") < guard.index("git checkout")


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize(
    ("branch", "lands"), [("main", True), ("other", False)], ids=["on-main", "elsewhere"]
)
def test_the_guard_moves_to_a_commit_on_main_and_refuses_another(tmp_path, branch, lands):
    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        )
        return done.stdout.strip()

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "one")
    git("checkout", "-q", "-b", "other")
    git("commit", "-q", "--allow-empty", "-m", "two")
    wanted = {"other": git("rev-parse", "HEAD"), "main": git("rev-parse", "main")}[branch]
    git("checkout", "-q", "main")
    git("commit", "-q", "--allow-empty", "-m", "three")
    head = git("rev-parse", "HEAD")
    guard = _steps(_publish_job())[1]["run"]
    done = subprocess.run(
        ["bash", "-e", "-c", guard],
        cwd=tmp_path,
        env={**os.environ, "SHA": wanted},
        capture_output=True,
        text=True,
    )
    assert (done.returncode == 0) is lands
    assert git("rev-parse", "HEAD") == (wanted if lands else head)


def test_the_pushed_image_is_the_one_the_smoke_test_ran():
    """Smoke test, then tag and push the loaded image, so the digest in GHCR
    is the bytes that passed. No rebuild between test and push."""
    job = _publish_job()
    names = [s.get("name", "") for s in _steps(job)]
    smoke = next(i for i, s in enumerate(_steps(job)) if "image-smoke.sh" in s.get("run", ""))
    push = next(i for i, s in enumerate(_steps(job)) if "docker push" in s.get("run", ""))
    assert smoke < push, names
    attest = next(
        i for i, s in enumerate(_steps(job)) if "attest-build-provenance" in s.get("uses", "")
    )
    assert push < attest
    with_ = _steps(job)[attest]["with"]
    assert with_["push-to-registry"] is True
    assert "digest" in with_["subject-digest"]


def test_publish_job_widens_only_what_it_needs():
    perms = _publish_job()["permissions"]
    assert perms == {
        "contents": "read",
        "packages": "write",
        "id-token": "write",
        "attestations": "write",
    }
    assert _publish_job()["timeout-minutes"] <= 45


def test_publishing_is_serialised_and_never_cancelled():
    concurrency = _load(IMAGES)["concurrency"]
    assert concurrency["cancel-in-progress"] is False


def test_old_sha_images_are_pruned_by_the_retention_tool():
    job = _load(IMAGES)["jobs"]["retention"]
    text = _run_text(job)
    assert "tools.ghcr_retention" in text
    assert "--keep" in text and "--min-age-days" in text
    assert job["permissions"]["packages"] == "write"
    assert job["needs"] == "publish"


def test_ci_runs_the_same_smoke_script_on_pull_requests():
    """The size budget and the docker stop drain check gate a merge, not only
    the publish after it."""
    assert "deploy/scripts/image-smoke.sh" in _run_text(_load(CI)["jobs"]["image"])


def test_smoke_script_checks_size_drain_and_basics():
    text = SMOKE.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash")
    assert "set -euo pipefail" in text
    # Size budget: fail above 1.5 GB unless the caller sets another.
    assert 'IMAGE_MAX_MB="${IMAGE_MAX_MB:-1536}"' in text
    # Runs under an init, as compose.pc.yaml does (init: true).
    assert "--init" in text
    # docker stop must end the app by itself, well before the kill.
    assert "docker stop" in text
    assert "OOMKilled" in text
    assert "ExitCode" in text
    assert "137" in text
    # The result must not depend on the time of day: a trading run due soon
    # refuses the stop, so the check runs without that wait.
    assert "trading_lead_minutes = 0" in text
    # The basics the old inline smoke test checked.
    assert "/app/web/dist/index.html" in text
    assert "stonks db init" in text
    assert "10001" in text
