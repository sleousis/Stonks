"""deploy/scripts/lib.sh: which services deploy, rollback, backup and
restore stop and start, and which the host check expects to run."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

LIB = Path(__file__).parents[2] / "deploy" / "scripts" / "lib.sh"
BASH = shutil.which("bash")

needs_bash = pytest.mark.skipif(
    BASH is None or sys.platform == "win32", reason="needs a POSIX bash"
)


def _run(tmp_path: Path, profiles: str, function: str) -> list[str]:
    (tmp_path / ".env").write_text(f"COMPOSE_PROFILES={profiles}\n", encoding="utf-8")
    out = subprocess.run(
        [BASH, "-c", f'. "$1"; {function}', "lib", str(LIB)],
        env={"DEPLOY_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.split()


@needs_bash
@pytest.mark.parametrize(
    ("profiles", "expected"),
    [
        ("", ["api", "caddy"]),
        ("scheduler", ["api", "caddy", "scheduler"]),
        ("scheduler,lab-worker", ["api", "caddy", "scheduler", "lab-worker"]),
        ("lab-worker,ai", ["api", "caddy", "lab-worker"]),
    ],
)
def test_expected_services_follow_the_profiles(tmp_path, profiles, expected):
    assert _run(tmp_path, profiles, "expected_services") == expected


@needs_bash
def test_the_lab_worker_counts_as_a_writer_of_the_data_volume(tmp_path):
    """It writes job state to state.sqlite, so a snapshot, a migration or a
    restore must not run while it is up."""
    writers = _run(tmp_path, "scheduler,lab-worker", "expected_services | grep -v caddy")
    assert writers == ["api", "scheduler", "lab-worker"]


@needs_bash
def test_deploy_refuses_the_placeholder_api_token(tmp_path):
    """``change-me`` was the example value, and the legacy token signs in as
    the admin. deploy.sh stops before it touches anything."""
    shutil.copytree(LIB.parent, tmp_path / "scripts")
    (tmp_path / ".env").write_text("STONKS_API_TOKEN=change-me\n", encoding="utf-8")
    out = subprocess.run(
        [BASH, str(tmp_path / "scripts" / "deploy.sh"), "v1.0.0"],
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 2
    assert "STONKS_API_TOKEN" in out.stderr
    assert not (tmp_path / ".previous-tag").exists()


def test_the_example_env_has_no_working_placeholder_credentials():
    values = {}
    for name in (".env.example", "backup.env.example"):
        example = (LIB.parents[1] / name).read_text(encoding="utf-8")
        values.update(
            line.split("=", 1)
            for line in example.splitlines()
            if "=" in line and not line.lstrip().startswith("#")
        )
    for key in ("STONKS_API_TOKEN", "RESTIC_PASSWORD", "STONKS_SECRET_KEYS"):
        assert values[key] == "", f"{key} must be empty in the example, not a guessable value"


FAKE_DOCKER = r"""#!/usr/bin/env bash
# Records every call. With FAKE_BROKEN set, "compose up" fails and the api
# never turns healthy (a broken release and a broken rollback). The helper
# container's command runs for real, with every mount target replaced by the
# folder behind it, so a snapshot and a restore work on real files. The api
# and the scheduler run until something stops them ($FAKE_LOG.stopped).
printf '%s\n' "$*" >> "$FAKE_LOG"
case "$*" in
"run --rm "*)
	shift 2
	mounts=() args=()
	if [ "$1" = --name ]; then
		mkdir "$FAKE_LOG.$2" || exit 125 # docker refuses a name in use
		trap 'rmdir "$FAKE_LOG.'"$2"'"' EXIT
		shift 2
	fi
	while [ "$1" = -v ]; do mounts+=("$2"); shift 2; done
	shift # the image
	for arg in "$@"; do
		for mount in "${mounts[@]}"; do
			IFS=: read -r from to _ <<<"$mount"
			arg="$(sed -E "s#(^|[ \"'])$to(/|[ \"']|\$)#\1$from\2#g" <<<"$arg")"
		done
		args+=("$arg")
	done
	"${args[@]}"
	exit
	;;
*"import stonks.ops.server_backup"*) [ -z "${FAKE_API_DOWN:-}" ] && [ ! -e "$FAKE_LOG.stopped" ] || exit 1 ;;
*"import stonks.ops.secure_restored"*) [ -z "${FAKE_NO_SECURE:-}" ] || exit 1 ;;
*"-m stonks.ops.secure_restored"*)
	printf 'secure-tag %s\n' "${STONKS_IMAGE_TAG:-}" >> "$FAKE_LOG"
	[ -z "${FAKE_SECURE:-}" ] || sh -c "$FAKE_SECURE" || exit 1
	;;
*"stonks db init"*) [ -z "${FAKE_DB_INIT:-}" ] || sh -c "$FAKE_DB_INIT" || exit 1 ;;
*"exec -T api python -m stonks.ops backup"*) [ -z "${FAKE_BACKUP_FAIL:-}" ] || exit 1 ;;
*"stonks ops drain"*) [ -z "${FAKE_DRAIN_FAIL:-}" ] || { echo "2 approved order ticket(s)" >&2; exit 2; } ;;
*"'drain'"*) [ -z "${FAKE_NO_DRAIN:-}" ] || exit 1 ;;
*" pull"*) printf 'pull-tag %s\n' "${STONKS_IMAGE_TAG:-}" >> "$FAKE_LOG"; [ -z "${FAKE_PULL_FAIL:-}" ] || exit 1 ;;
*" stop "*) touch "$FAKE_LOG.stopped" ;;
*" start "*) rm -f "$FAKE_LOG.stopped" ;;
*" up "*) [ -z "${FAKE_BROKEN:-}" ] || exit 1; rm -f "$FAKE_LOG.stopped" ;;
*" ps --status running --services"*)
	[ -z "${FAKE_PS_FAIL:-}" ] || exit 1
	echo caddy
	[ ! -e "$FAKE_LOG.stopped" ] || exit 0
	[ -n "${FAKE_API_DOWN:-}" ] || echo api
	echo scheduler
	;;
*" ps -q api"*) echo cid ;;
"image inspect"*) echo "ghcr.io/example/stonks@sha256:feed" ;;
inspect*) [ -z "${FAKE_BROKEN:-}" ] || exit 1; echo healthy ;;
esac
exit 0
"""

#: The GitHub CLI: records the call and fails with FAKE_GH_FAIL set.
FAKE_GH = """#!/usr/bin/env bash
printf 'gh %s\n' "$*" >> "$FAKE_LOG"
[ -z "${FAKE_GH_FAIL:-}" ] || exit 1
exit 0
"""


def _server(tmp_path: Path, deployed: str, previous: str | None = None) -> Path:
    """A deploy folder with fake docker, curl, sleep and crontab."""
    deploy_dir = tmp_path / "deploy"
    shutil.copytree(LIB.parent, deploy_dir / "scripts")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for name, body in {
        "docker": FAKE_DOCKER,
        "gh": FAKE_GH,
        "curl": '#!/bin/sh\n[ -z "$FAKE_BROKEN" ] || exit 7\n',
        "sleep": "#!/bin/sh\nexit 0\n",
        "crontab": "#!/bin/sh\ncat >/dev/null\n",
        "chown": "#!/bin/sh\nexit 0\n",  # the tests do not run as root
    }.items():
        (fake_bin / name).write_text(body, encoding="utf-8", newline="\n")
        (fake_bin / name).chmod(0o755)
    data = tmp_path / "srv" / "data"
    data.mkdir(parents=True)
    (tmp_path / "srv" / "snapshots").mkdir()
    (deploy_dir / ".env").write_text(
        f"STONKS_IMAGE=ghcr.io/example/stonks\nSTONKS_IMAGE_TAG={deployed}\nSTONKS_DATA_PATH={data}\n"
        "COMPOSE_PROFILES=scheduler\nSTONKS_API_TOKEN=x\n",
        encoding="utf-8",
    )
    (deploy_dir / ".deployed-tag").write_text(f"{deployed}\n", encoding="utf-8")
    if previous:
        (deploy_dir / ".previous-tag").write_text(f"{previous}\n", encoding="utf-8")
    (deploy_dir / "crontab").write_text("", encoding="utf-8")
    return deploy_dir


def _deploy(
    deploy_dir: Path,
    *args: str,
    broken: bool = False,
    gh_fail: bool = False,
    script: str = "deploy.sh",
    **fake: str,
) -> subprocess.CompletedProcess:
    root = deploy_dir.parent
    return subprocess.run(
        [BASH, str(deploy_dir / "scripts" / script), *args],
        env={
            "PATH": f"{root / 'bin'}:/usr/bin:/bin",
            "FAKE_LOG": str(root / "docker.log"),
            "FAKE_BROKEN": "1" if broken else "",
            "FAKE_GH_FAIL": "1" if gh_fail else "",
            "HOME": str(root),
            **fake,
        },
        capture_output=True,
        text=True,
        check=False,
    )


@needs_bash
def test_a_failed_rollback_still_reports_its_outcome(tmp_path):
    """The new tag fails to start and so does the previous one. The rollback
    must still reach its health check and say the stack is not healthy,
    instead of dying on the failed ``compose up`` without a word."""
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    out = _deploy(deploy_dir, "v1.1.0", broken=True)
    assert out.returncode == 1
    assert "rollback to v1.0.0 is NOT healthy" in out.stderr
    assert "STONKS_IMAGE_TAG=v1.0.0" in (deploy_dir / ".env").read_text(encoding="utf-8")
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert calls.count(" up -d") == 2  # the new tag, then the rollback


@needs_bash
def test_a_good_deploy_records_the_tags(tmp_path):
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    out = _deploy(deploy_dir, "v1.1.0")
    assert out.returncode == 0, out.stderr
    assert (deploy_dir / ".deployed-tag").read_text(encoding="utf-8").strip() == "v1.1.0"
    assert (deploy_dir / ".previous-tag").read_text(encoding="utf-8").strip() == "v1.0.0"


# ---- the trading guard of a deploy, an upgrade and a rollback (REQ-OPS-DEP-17) --------


def _calls(tmp_path: Path) -> list[str]:
    log = tmp_path / "docker.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def _index(calls: list[str], part: str) -> int:
    return next(i for i, c in enumerate(calls) if part in f"{c} ")


@needs_bash
def test_a_deploy_drains_the_running_app_before_it_stops_anything(tmp_path):
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    out = _deploy(deploy_dir, "v1.1.0")
    assert out.returncode == 0, out.stderr
    calls = _calls(tmp_path)
    assert "pull-tag v1.1.0" in calls
    assert _index(calls, " pull ") < _index(calls, "stonks ops drain") < _index(calls, " stop ")
    assert "--override-reason" not in "\n".join(calls)


@needs_bash
@pytest.mark.parametrize(
    ("script", "args"), [("deploy.sh", ["v1.1.0"]), ("rollback.sh", ["v0.9.0"])]
)
def test_a_refused_drain_stops_the_deploy_and_changes_nothing(tmp_path, script, args):
    """Approved tickets in their submit window, or the intraday engine: the
    app refuses the drain, so nothing is stopped and the old tag stays."""
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    out = _deploy(deploy_dir, *args, script=script, FAKE_DRAIN_FAIL="1")
    assert out.returncode == 4
    assert "2 approved order ticket(s)" in out.stderr and "--override" in out.stderr
    assert not any(" stop " in f"{c} " or " up " in f"{c} " for c in _calls(tmp_path))
    assert "STONKS_IMAGE_TAG=v1.0.0" in (deploy_dir / ".env").read_text(encoding="utf-8")
    assert (deploy_dir / ".deployed-tag").read_text(encoding="utf-8").strip() == "v1.0.0"


@needs_bash
@pytest.mark.parametrize("script", ["deploy.sh", "rollback.sh"])
def test_an_override_needs_a_reason_and_reaches_the_audit_log(tmp_path, script):
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    for args in (["--override"], ["--override", "  "], ["--overide", "x"]):
        assert _deploy(deploy_dir, "v1.1.0", *args, script=script).returncode == 2, args
    assert _calls(tmp_path) == []
    out = _deploy(deploy_dir, "v1.1.0", "--override", "the broker's down", script=script)
    assert out.returncode == 0, out.stderr
    drain = _calls(tmp_path)[_index(_calls(tmp_path), "stonks ops drain")]
    assert "--override-reason the broker's down" in drain
    record = (tmp_path / "srv" / "deploy-overrides.log").read_text(encoding="utf-8")
    assert "v1.1.0" in record and "the broker's down" in record


@needs_bash
@pytest.mark.parametrize("broken", ["FAKE_NO_DRAIN", "FAKE_DRAIN_FAIL"])
def test_an_app_that_cannot_answer_needs_the_override(tmp_path, broken):
    """An older image without the drain, or an app that hangs: nobody knows
    whether trading runs, so only a person with a reason goes on."""
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    assert _deploy(deploy_dir, "v1.1.0", **{broken: "1"}).returncode == 4
    out = _deploy(deploy_dir, "v1.1.0", "--override", "hung since noon", **{broken: "1"})
    assert out.returncode == 0, out.stderr
    assert "hung since noon" in (tmp_path / "srv" / "deploy-overrides.log").read_text("utf-8")


@needs_bash
def test_a_server_whose_api_is_down_has_nothing_to_drain(tmp_path):
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    out = _deploy(deploy_dir, "v1.1.0", script="rollback.sh", FAKE_API_DOWN="1")
    assert not any("ops drain" in c for c in _calls(tmp_path)), out.stderr
    assert any(" stop " in f"{c} " for c in _calls(tmp_path))


@needs_bash
def test_docker_not_answering_is_not_an_app_that_is_down(tmp_path):
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    assert _deploy(deploy_dir, "v1.1.0", FAKE_PS_FAIL="1").returncode == 4
    assert not any(" stop " in f"{c} " for c in _calls(tmp_path))


@needs_bash
def test_a_missing_image_leaves_the_running_app_alone(tmp_path):
    """The old trap answered a failed pull with a rollback, which stopped the
    app that was running fine."""
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    out = _deploy(deploy_dir, "v1.1.0", FAKE_PULL_FAIL="1")
    assert out.returncode == 1 and "nothing was stopped" in out.stderr
    assert not any(" stop " in f"{c} " or "ops drain" in c for c in _calls(tmp_path))
    assert "STONKS_IMAGE_TAG=v1.0.0" in (deploy_dir / ".env").read_text(encoding="utf-8")


def test_the_deploy_workflow_passes_an_override_reason():
    text = (LIB.parents[2] / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    inputs = yaml.safe_load(text)[True]["workflow_dispatch"]["inputs"]
    assert inputs["override_reason"]["required"] is False
    # Quoted for the server's shell, never pasted into the script.
    assert "printf '%q " in text and text.count("inputs.override_reason") == 1


@needs_bash
def test_redeploying_the_same_tag_keeps_the_rollback_target(tmp_path):
    """Running the Deploy workflow again for the live tag must not make
    rollback.sh "roll back" to that same tag."""
    deploy_dir = _server(tmp_path, deployed="v1.1.0", previous="v1.0.0")
    out = _deploy(deploy_dir, "v1.1.0")
    assert out.returncode == 0, out.stderr
    assert (deploy_dir / ".deployed-tag").read_text(encoding="utf-8").strip() == "v1.1.0"
    assert (deploy_dir / ".previous-tag").read_text(encoding="utf-8").strip() == "v1.0.0"


@needs_bash
def test_deploy_verifies_the_provenance_of_the_pulled_digest(tmp_path):
    """REQ-OPS-CI-12: gh checks the digest the registry gave, for the owner
    named in the ghcr.io image, before anything stops."""
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    out = _deploy(deploy_dir, "v1.1.0")
    assert out.returncode == 0, out.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8").splitlines()
    verify = next(i for i, c in enumerate(calls) if c.startswith("gh attestation verify"))
    assert "oci://ghcr.io/example/stonks@sha256:feed" in calls[verify]
    assert "--owner example" in calls[verify]
    assert verify < next(i for i, c in enumerate(calls) if " stop " in c)


@needs_bash
def test_the_last_image_pulled_is_the_one_that_was_verified(tmp_path):
    """REQ-OPS-CI-12: a tag can move between two pulls, so nothing is pulled
    after the check and before the new version starts."""
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    out = _deploy(deploy_dir, "v1.1.0")
    assert out.returncode == 0, out.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8").splitlines()
    verify = next(i for i, c in enumerate(calls) if c.startswith("gh attestation verify"))
    start = next(i for i, c in enumerate(calls) if " up " in f"{c} ")
    assert verify < start
    pulls = [i for i, c in enumerate(calls) if " pull" in f" {c}"]
    assert pulls and max(pulls) < verify


@needs_bash
def test_an_image_whose_provenance_fails_never_runs(tmp_path):
    """REQ-OPS-CI-12: nothing is stopped, migrated or started, and the
    recorded tags stay as they were."""
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    out = _deploy(deploy_dir, "v1.1.0", gh_fail=True)
    assert out.returncode == 1
    assert "provenance" in out.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert " stop " not in calls and " up " not in calls and "db init" not in calls
    env = (deploy_dir / ".env").read_text(encoding="utf-8")
    assert "STONKS_IMAGE_TAG=v1.0.0" in env
    assert (deploy_dir / ".deployed-tag").read_text(encoding="utf-8").strip() == "v1.0.0"


@needs_bash
def test_an_image_with_no_known_owner_is_refused(tmp_path):
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    env = deploy_dir / ".env"
    env.write_text(
        env.read_text(encoding="utf-8").replace("ghcr.io/example/stonks", "stonks"),
        encoding="utf-8",
    )
    out = _deploy(deploy_dir, "v1.1.0")
    assert out.returncode == 1
    assert "STONKS_PROVENANCE_OWNER" in out.stderr


@needs_bash
def test_the_provenance_check_can_be_switched_off_with_a_warning(tmp_path):
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    env = deploy_dir / ".env"
    env.write_text(
        env.read_text(encoding="utf-8") + "STONKS_VERIFY_PROVENANCE=false\n", encoding="utf-8"
    )
    out = _deploy(deploy_dir, "v1.1.0", gh_fail=True)
    assert out.returncode == 0, out.stderr
    assert "provenance check skipped" in out.stderr


@needs_bash
def test_rollback_checks_the_older_image_first(tmp_path):
    deploy_dir = _server(tmp_path, deployed="v1.1.0", previous="v1.0.0")
    out = _deploy(deploy_dir, "v1.0.0", gh_fail=True, script="rollback.sh")
    assert out.returncode == 1
    assert "provenance" in out.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert " stop " not in calls and " up " not in calls


def test_the_example_env_lists_the_telegram_and_assistant_secrets_empty():
    """Both are env-only secrets the app reads (review wave 2): the deploy
    template names them, empty, so an operator finds where they go."""
    example = (LIB.parents[1] / ".env.example").read_text(encoding="utf-8")
    values = dict(
        line.split("=", 1)
        for line in example.splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    )
    for key in ("STONKS_TELEGRAM_BOT_TOKEN", "STONKS_ASSISTANT_API_KEY"):
        assert values.get(key) == "", f"{key} must be listed empty in deploy/.env.example"


# ---- Backup secrets live in deploy/backup.env, away from the app ----------

COMPOSE = LIB.parents[1] / "compose.yaml"
BACKUP_EXAMPLE = LIB.parents[1] / "backup.env.example"
#: What a compromised app container must never read: the restic password
#: and bucket keys could read or delete the off-server backups, and the
#: host-side ping URLs could fake a healthy backup or host.
BACKUP_KEYS = {
    "RESTIC_REPOSITORY",
    "RESTIC_PASSWORD",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_DEFAULT_REGION",
    "B2_ACCOUNT_ID",
    "B2_ACCOUNT_KEY",
    "HC_PING_BACKUP",
    "HC_PING_RESTORE_TEST",
    "HC_PING_HOST",
}


def _assignments(path: Path, *, commented: bool = False) -> dict[str, str]:
    """KEY=value lines, optionally also the commented-out ``# KEY=value`` ones."""
    found = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if commented and line.startswith("#"):
            line = line.lstrip("#").strip()
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            if key.isupper() and " " not in key:
                found[key] = value
    return found


def _env_files(service: dict) -> list[str]:
    return [item["path"] if isinstance(item, dict) else item for item in service["env_file"]]


def test_the_app_containers_never_get_the_backup_env_file():
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    for name in ("api", "scheduler", "lab-worker"):
        assert _env_files(compose["services"][name]) == [".env"], name
    assert _env_files(compose["services"]["restic"]) == ["backup.env"]


def test_the_backup_secrets_moved_out_of_the_app_example():
    app_keys = set(_assignments(LIB.parents[1] / ".env.example", commented=True))
    assert not app_keys & BACKUP_KEYS, "backup secrets belong in backup.env.example"


def test_the_backup_example_lists_every_backup_key_with_no_working_secret():
    values = _assignments(BACKUP_EXAMPLE, commented=True)
    assert set(values) == BACKUP_KEYS
    for key in ("RESTIC_PASSWORD", "AWS_SECRET_ACCESS_KEY", "B2_ACCOUNT_KEY"):
        assert values[key] == "", f"{key} must be empty in the example"


def test_lib_names_the_same_backup_keys_as_the_example():
    """lib.sh's list drives the old-layout warning and the migration."""
    text = LIB.read_text(encoding="utf-8")
    line = next(row for row in text.splitlines() if row.startswith("BACKUP_ENV_KEYS="))
    assert set(line.split("=", 1)[1].strip('"').split()) == BACKUP_KEYS


def test_git_ignores_the_real_backup_env():
    ignored = (LIB.parents[1] / ".gitignore").read_text(encoding="utf-8").split()
    assert "backup.env" in ignored


def _lib(deploy_dir: Path, function: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [BASH, "-c", f'. "$1"; {function}', "lib", str(LIB)],
        env={"DEPLOY_DIR": str(deploy_dir), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )


@needs_bash
def test_backup_env_get_prefers_backup_env_and_falls_back_to_the_old_layout(tmp_path):
    (tmp_path / ".env").write_text("RESTIC_PASSWORD=old\nHC_PING_BACKUP=hc-old\n")
    (tmp_path / "backup.env").write_text("RESTIC_PASSWORD=new\n")
    assert _lib(tmp_path, "backup_env_get RESTIC_PASSWORD").stdout == "new"
    assert _lib(tmp_path, "backup_env_get HC_PING_BACKUP").stdout == "hc-old"
    assert _lib(tmp_path, "backup_env_get HC_PING_HOST fallback").stdout == "fallback"


@needs_bash
def test_legacy_backup_keys_lists_only_filled_backup_keys_left_in_env(tmp_path):
    (tmp_path / ".env").write_text("RESTIC_PASSWORD=secret\nAWS_ACCESS_KEY_ID=\nEODHD_API_KEY=x\n")
    assert _lib(tmp_path, "legacy_backup_keys").stdout.split() == ["RESTIC_PASSWORD"]


def _migrate(deploy_dir: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [BASH, str(deploy_dir / "scripts" / "migrate-backup-env.sh")],
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )


@needs_bash
def test_the_migration_moves_the_backup_keys_out_of_env(tmp_path):
    shutil.copytree(LIB.parent, tmp_path / "scripts")
    (tmp_path / ".env").write_text(
        "EODHD_API_KEY=e\nRESTIC_REPOSITORY=s3:x\nRESTIC_PASSWORD=pw\n"
        "AWS_ACCESS_KEY_ID=\nHC_PING_BACKUP=https://hc/1\nHC_PING_TICK=https://hc/2\n"
    )
    out = _migrate(tmp_path)
    assert out.returncode == 0, out.stderr
    env = (tmp_path / ".env").read_text()
    backup = (tmp_path / "backup.env").read_text()
    assert env == "EODHD_API_KEY=e\nHC_PING_TICK=https://hc/2\n"
    for line in ("RESTIC_REPOSITORY=s3:x", "RESTIC_PASSWORD=pw", "HC_PING_BACKUP=https://hc/1"):
        assert line in backup.splitlines()
    assert (tmp_path / "backup.env").stat().st_mode & 0o777 == 0o600
    # A second run changes nothing.
    again = _migrate(tmp_path)
    assert again.returncode == 0, again.stderr
    assert (tmp_path / "backup.env").read_text() == backup


@needs_bash
def test_the_migration_drops_a_value_backup_env_already_holds(tmp_path):
    shutil.copytree(LIB.parent, tmp_path / "scripts")
    (tmp_path / ".env").write_text("RESTIC_PASSWORD=pw\n")
    (tmp_path / "backup.env").write_text("RESTIC_PASSWORD='pw'\n")
    out = _migrate(tmp_path)
    assert out.returncode == 0, out.stderr
    assert (tmp_path / "backup.env").read_text() == "RESTIC_PASSWORD='pw'\n"
    assert (tmp_path / ".env").read_text() == ""
    assert "RESTIC_PASSWORD" in out.stderr  # says which old value it dropped


@needs_bash
def test_deploy_warns_while_backup_secrets_sit_in_env(tmp_path):
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    with (deploy_dir / ".env").open("a") as env:
        env.write("RESTIC_PASSWORD=pw\n")
    out = _deploy(deploy_dir, "v1.1.0")
    assert out.returncode == 0, out.stderr
    assert "migrate-backup-env.sh" in out.stderr
    assert "RESTIC_PASSWORD" in out.stderr


@needs_bash
def test_deploy_is_quiet_about_the_layout_once_migrated(tmp_path):
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    (deploy_dir / "backup.env").write_text("RESTIC_PASSWORD=pw\n")
    out = _deploy(deploy_dir, "v1.1.0")
    assert out.returncode == 0, out.stderr
    assert "migrate-backup-env.sh" not in out.stderr


def _backup(deploy_dir: Path, *, app_backup_fails: bool = False) -> subprocess.CompletedProcess:
    shutil.copytree(LIB.parents[1] / "backup", deploy_dir / "backup")
    root = deploy_dir.parent
    return subprocess.run(
        [BASH, str(deploy_dir / "backup" / "backup.sh")],
        env={
            "PATH": f"{root / 'bin'}:/usr/bin:/bin",
            "FAKE_LOG": str(root / "docker.log"),
            "FAKE_BROKEN": "",
            "FAKE_BACKUP_FAIL": "1" if app_backup_fails else "",
            "HOME": str(root),
        },
        capture_output=True,
        text=True,
        check=False,
    )


@needs_bash
def test_the_nightly_backup_is_taken_by_the_running_api(tmp_path):
    """The api holds the lake: it takes the snapshot while it runs, and
    restic uploads /data/backups. No writer is stopped."""
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    (deploy_dir / "backup.env").write_text("RESTIC_REPOSITORY=s3:x\nRESTIC_PASSWORD=pw\n")
    out = _backup(deploy_dir)
    assert out.returncode == 0, out.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8").splitlines()
    assert any("stonks.ops backup --server http://127.0.0.1:8000" in c for c in calls)
    assert any("restic backup" in c and "/data/backups" in c for c in calls)
    assert not any(" stop " in f" {c} " for c in calls), calls


@needs_bash
def test_a_failed_api_backup_fails_the_run_and_keeps_the_writers_up(tmp_path):
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    (deploy_dir / "backup.env").write_text("RESTIC_REPOSITORY=s3:x\nRESTIC_PASSWORD=pw\n")
    out = _backup(deploy_dir, app_backup_fails=True)
    assert out.returncode == 1
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8").splitlines()
    assert not any(" stop " in f" {c} " for c in calls), calls
    assert not any("restic backup" in c for c in calls)


@needs_bash
def test_backup_still_runs_on_the_old_layout_and_says_how_to_migrate(tmp_path):
    """Until the operator moves the keys, restic gets them by name from the
    script's environment, never as values on the command line."""
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    with (deploy_dir / ".env").open("a") as env:
        env.write("RESTIC_REPOSITORY=s3:x\nRESTIC_PASSWORD=pw-secret\n")
    out = _backup(deploy_dir)
    assert out.returncode == 0, out.stderr
    assert "migrate-backup-env.sh" in out.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert "-e RESTIC_PASSWORD" in calls
    assert "pw-secret" not in calls


@needs_bash
def test_backup_reads_backup_env_and_passes_nothing_extra(tmp_path):
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    (deploy_dir / "backup.env").write_text("RESTIC_REPOSITORY=s3:x\nRESTIC_PASSWORD=pw\n")
    out = _backup(deploy_dir)
    assert out.returncode == 0, out.stderr
    assert "migrate-backup-env.sh" not in out.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert "run --rm -T restic backup" in calls
    assert "-e RESTIC" not in calls


EXAMPLE_BACKUP_ENV = LIB.parents[1] / "backup.env.example"


@needs_bash
def test_an_unfilled_backup_env_does_not_hide_the_old_layout(tmp_path):
    """A copy of backup.env.example has empty values and a placeholder
    repository. Those are not set, so the values in .env still count."""
    (tmp_path / ".env").write_text("RESTIC_REPOSITORY=s3:real\nRESTIC_PASSWORD=pw\n")
    shutil.copy(EXAMPLE_BACKUP_ENV, tmp_path / "backup.env")
    assert _lib(tmp_path, "backup_env_get RESTIC_REPOSITORY").stdout == "s3:real"
    assert _lib(tmp_path, "backup_env_get RESTIC_PASSWORD").stdout == "pw"
    assert _lib(tmp_path, "backup_env_get HC_PING_HOST fallback").stdout == "fallback"


@needs_bash
def test_every_example_value_counts_as_unset(tmp_path):
    (tmp_path / ".env").write_text("")
    shutil.copy(EXAMPLE_BACKUP_ENV, tmp_path / "backup.env")
    for key in BACKUP_KEYS:
        assert _lib(tmp_path, f"backup_env_get {key} unset").stdout == "unset", key


@needs_bash
def test_the_migration_fills_a_backup_env_copied_from_the_example(tmp_path):
    """The docs say to copy the example first. Its empty and placeholder
    lines take the real values from .env, and nothing is lost."""
    shutil.copytree(LIB.parent, tmp_path / "scripts")
    (tmp_path / ".env").write_text(
        "EODHD_API_KEY=e\nRESTIC_REPOSITORY=s3:real\nRESTIC_PASSWORD=pw\n"
        "AWS_ACCESS_KEY_ID=kid\nAWS_SECRET_ACCESS_KEY=sk\n"
    )
    shutil.copy(EXAMPLE_BACKUP_ENV, tmp_path / "backup.env")
    out = _migrate(tmp_path)
    assert out.returncode == 0, out.stderr
    assert (tmp_path / ".env").read_text() == "EODHD_API_KEY=e\n"
    lines = (tmp_path / "backup.env").read_text().splitlines()
    for line in (
        "RESTIC_REPOSITORY=s3:real",
        "RESTIC_PASSWORD=pw",
        "AWS_ACCESS_KEY_ID=kid",
        "AWS_SECRET_ACCESS_KEY=sk",
    ):
        assert lines.count(line) == 1, line
    for key in ("RESTIC_REPOSITORY", "RESTIC_PASSWORD", "AWS_ACCESS_KEY_ID"):
        assert sum(row.startswith(f"{key}=") for row in lines) == 1, key
    assert "your-bucket" not in "\n".join(lines)
    # The comments of the example stay.
    assert any(row.startswith("# ---- Off-server backups") for row in lines)


@needs_bash
def test_the_migration_keeps_a_conflicting_value_in_env(tmp_path):
    """Two different real values: the script cannot know which one is
    right, so it never deletes either. It says so and leaves .env alone."""
    shutil.copytree(LIB.parent, tmp_path / "scripts")
    (tmp_path / ".env").write_text("RESTIC_PASSWORD=old\nAWS_ACCESS_KEY_ID=same\n")
    (tmp_path / "backup.env").write_text("RESTIC_PASSWORD=new\nAWS_ACCESS_KEY_ID=same\n")
    out = _migrate(tmp_path)
    assert out.returncode == 1
    assert (tmp_path / "backup.env").read_text() == "RESTIC_PASSWORD=new\nAWS_ACCESS_KEY_ID=same\n"
    assert (tmp_path / ".env").read_text() == "RESTIC_PASSWORD=old\n"
    assert "RESTIC_PASSWORD" in out.stderr


@needs_bash
def test_backup_on_the_old_layout_ignores_an_unfilled_backup_env(tmp_path):
    deploy_dir = _server(tmp_path, deployed="v1.0.0")
    with (deploy_dir / ".env").open("a") as env:
        env.write("RESTIC_REPOSITORY=s3:x\nRESTIC_PASSWORD=pw-secret\n")
    shutil.copy(EXAMPLE_BACKUP_ENV, deploy_dir / "backup.env")
    out = _backup(deploy_dir)
    assert out.returncode == 0, out.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert "-e RESTIC_REPOSITORY" in calls
    assert "-e RESTIC_PASSWORD" in calls
    assert "pw-secret" not in calls


@needs_bash
@pytest.mark.parametrize(
    ("line", "value"),
    [
        ("K=plain", "plain"),
        ('K="double"', "double"),
        ("K='single'", "single"),
        ("K=s3cr3t  # from vault", "s3cr3t"),
        ("K=s3cr3t # note", "s3cr3t"),
        ("K=pa#ss", "pa#ss"),
        ("K='a # b'", "a # b"),
        ('K="a # b"  # note', "a # b"),
        (r'K="say \"hi\" \\ done"', r'say "hi" \ done'),
        (r"K='no \escapes'", r"no \escapes"),
        ("K=trailing   ", "trailing"),
        ("K=", ""),
    ],
)
def test_file_get_reads_values_the_way_compose_does(tmp_path, line, value):
    """On the old layout the scripts pass .env values to restic themselves,
    so they must read quotes and comments as Compose's env_file does."""
    (tmp_path / "f.env").write_text(f"{line}\n")
    assert _lib(tmp_path, 'file_get "$DEPLOY_DIR/f.env" K').stdout == value
