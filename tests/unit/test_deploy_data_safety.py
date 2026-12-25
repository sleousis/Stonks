"""A server deploy, a rollback and a disaster restore never lose the data
folder: the live data changes only when a complete snapshot is ready to take
its place, and what a restore replaces is moved aside, not deleted.

The real scripts run against the stand-in docker of test_deploy_lib, which
runs the helper container's commands on real files."""

from __future__ import annotations

import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from tests.unit.test_deploy_lib import BASH, LIB, _calls, _deploy, _server, needs_bash

#: Breaks the tar mode named in FAKE_TAR the way a full disk does: part of
#: the output is there. FAKE_TAR_QUIET keeps the exit code 0, as a tool that
#: does not notice would.
FAKE_TAR = r"""#!/usr/bin/env bash
PATH=/usr/bin:/bin tar "$@" || exit
[ "${FAKE_TAR:-}" = "$1" ] || exit 0
case "$1" in
czf) truncate -s "$(($(stat -c %s "$2") / 2))" "$2" ;;
xzf) rm -f "$4/state.sqlite" ;;
esac
[ -z "${FAKE_TAR_QUIET:-}" ] || exit 0
echo "tar: write error: No space left on device" >&2
exit 1
"""

#: The container dies before its rename number FAKE_CRASH_AT, once.
FAKE_MV = r"""#!/usr/bin/env bash
if [ -n "${FAKE_CRASH_AT:-}" ]; then
	printf x >>"$FAKE_LOG.renames"
	if [ "$(stat -c %s "$FAKE_LOG.renames")" = "$FAKE_CRASH_AT" ]; then
		kill -9 "$PPID"
		exit 137
	fi
fi
PATH=/usr/bin:/bin exec mv "$@"
"""

#: The container dies while it deletes, once: part of it is gone.
FAKE_RM = r"""#!/usr/bin/env bash
if [ "$1" = -rf ] && [ -n "${FAKE_CRASH_RM:-}" ]; then
	PATH=/usr/bin:/bin rm -f "$2/lake.duckdb"
	kill -9 "$PPID"
	exit 137
fi
PATH=/usr/bin:/bin exec rm "$@"
"""

#: Says how much room is free, in KB.
FAKE_DF = r"""#!/usr/bin/env bash
[ -n "${FAKE_FREE_KB:-}" ] || PATH=/usr/bin:/bin exec df "$@"
printf 'Filesystem 1024-blocks Used Available Capacity Mounted\nx 1 1 %s 1%% /x\n' "$FAKE_FREE_KB"
"""

LIVE = {
    "lake.duckdb": b"lake " * 60_000,
    "state.sqlite": b"orders " * 30_000,
    "artifacts/mom/model.bin": b"model",
    "backups/nightly.zip": b"kept",
    ".marker": b"hidden",
}


def _write(folder: Path, files: dict[str, bytes]) -> None:
    for name, body in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(body)


def _read(folder: Path) -> dict[str, bytes]:
    """Every file of the data folder, without what a restore moved aside."""
    return {
        str(p.relative_to(folder)): p.read_bytes()
        for p in sorted(folder.rglob("*"))
        if p.is_file() and not p.relative_to(folder).parts[0].startswith("pre-restore-")
    }


def _set_aside(folder: Path) -> list[dict[str, bytes]]:
    return [_read(p) for p in sorted(folder.glob("pre-restore-*"))]


@pytest.fixture
def server(tmp_path) -> Path:
    """The deploy folder of a server at v1.0.0 with real files in /data."""
    deploy_dir = _server(tmp_path, deployed="v1.0.0", previous="v0.9.0")
    shutil.copytree(LIB.parents[1] / "backup", deploy_dir / "backup")
    for name, body in {"tar": FAKE_TAR, "mv": FAKE_MV, "rm": FAKE_RM, "df": FAKE_DF}.items():
        (tmp_path / "bin" / name).write_text(body, encoding="utf-8", newline="\n")
        (tmp_path / "bin" / name).chmod(0o755)
    _write(tmp_path / "srv" / "data", LIVE)
    return deploy_dir


def _data(server: Path) -> Path:
    return server.parent / "srv" / "data"


def _snapshots(server: Path) -> list[str]:
    return sorted(p.name for p in (server.parent / "srv" / "snapshots").iterdir())


#: A migration that changes both stores and then fails.
BAD_MIGRATION = 'cd "$FAKE_DATA" && echo new >lake.duckdb && echo new >state.sqlite && exit 1'


@needs_bash
@pytest.mark.parametrize("quiet", ["", "1"])
def test_a_snapshot_that_did_not_finish_never_reaches_the_live_data(server, quiet):
    """The disk fills up while the snapshot is written. Nothing had changed
    yet, so the previous version starts again on the data as it was."""
    out = _deploy(server, "v1.1.0", FAKE_TAR="czf", FAKE_TAR_QUIET=quiet)
    assert out.returncode == 1
    assert _read(_data(server)) == LIVE
    assert _snapshots(server) == [], "half a snapshot must not look like a good one"
    assert "restored" not in out.stderr
    assert not any("db init" in c for c in _calls(server.parent))
    assert "STONKS_IMAGE_TAG=v1.0.0" in (server / ".env").read_text(encoding="utf-8")
    assert "rolled back to v1.0.0" in out.stderr


@needs_bash
def test_a_failed_migration_puts_the_snapshot_back(server):
    out = _deploy(server, "v1.1.0", FAKE_DB_INIT=BAD_MIGRATION, FAKE_DATA=str(_data(server)))
    assert out.returncode == 1
    assert _read(_data(server)) == LIVE
    assert "rolled back to v1.0.0" in out.stderr
    # What the failed version wrote stays on the disk, and the log says where.
    (aside,) = _set_aside(_data(server))
    assert aside["state.sqlite"] == b"new\n"
    assert "kept in the pre-restore folder" in out.stderr
    assert f"{_data(server)}/pre-restore-" in out.stderr


@needs_bash
def test_a_snapshot_that_does_not_unpack_leaves_the_data_alone(server):
    """The migration changed the data and the snapshot cannot be unpacked.
    The migrated data is all there is, so it stays, and the alert says so."""
    out = _deploy(
        server,
        "v1.1.0",
        FAKE_TAR="xzf",
        FAKE_DB_INIT=BAD_MIGRATION,
        FAKE_DATA=str(_data(server)),
    )
    assert out.returncode == 1
    assert _read(_data(server)) == {**LIVE, "lake.duckdb": b"new\n", "state.sqlite": b"new\n"}
    assert "error: the snapshot could not be put back" in out.stderr
    assert "restored " not in out.stderr
    assert len(_snapshots(server)) == 1


def _snapshot_of(server: Path, name: str, files: dict[str, bytes]) -> Path:
    source = server.parent / "source"
    _write(source, files)
    path = server.parent / "srv" / "snapshots" / name
    with tarfile.open(path, "w:gz") as tar:
        tar.add(source, arcname=".")
    return path


OLDER = {"lake.duckdb": b"older lake", "state.sqlite": b"older state"}
OLD_SNAPSHOT = "pre-v1.0.0-20260101T000000Z.tar.gz"
#: The app's own backups are never part of a snapshot, so they stay in place.
BACKUPS = {"backups/nightly.zip": b"kept"}
REPLACED = {name: body for name, body in LIVE.items() if name not in BACKUPS}


@needs_bash
def test_rollback_with_data_swaps_in_the_snapshot_and_keeps_the_newer_data(server):
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    out = _deploy(server, "--with-data", script="rollback.sh")
    assert out.returncode == 0, out.stderr
    assert _read(_data(server)) == {**OLDER, **BACKUPS}
    assert _set_aside(_data(server)) == [REPLACED]


@needs_bash
def test_rollback_refuses_a_broken_snapshot_and_starts_the_app_again(server):
    snapshot = _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    snapshot.write_bytes(snapshot.read_bytes()[:-20])
    out = _deploy(server, "--with-data", script="rollback.sh")
    assert out.returncode == 1
    assert _read(_data(server)) == LIVE
    assert "restored " not in out.stderr
    assert (server / ".deployed-tag").read_text(encoding="utf-8").strip() == "v1.0.0"
    assert "STONKS_IMAGE_TAG=v1.0.0" in (server / ".env").read_text(encoding="utf-8")
    calls = _calls(server.parent)
    assert any(" start api" in c for c in calls) and not any(" up -d" in c for c in calls)


@needs_bash
def test_rollback_without_its_safety_copy_changes_nothing(server):
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    out = _deploy(server, "--with-data", script="rollback.sh", FAKE_TAR="czf")
    assert out.returncode == 1
    assert _read(_data(server)) == LIVE and _set_aside(_data(server)) == []
    assert _snapshots(server) == [OLD_SNAPSHOT]
    assert any(" start api" in c for c in _calls(server.parent))


@needs_bash
def test_rollback_without_a_snapshot_stops_nothing(server):
    out = _deploy(server, "--with-data", script="rollback.sh")
    assert out.returncode == 1 and "no pre-deploy snapshot" in out.stderr
    assert not any(" stop " in f"{c} " or "ops drain" in c for c in _calls(server.parent))


@needs_bash
@pytest.mark.parametrize(
    ("script", "args"), [("deploy.sh", ["v1.1.0"]), ("rollback.sh", ["--with-data"])]
)
@pytest.mark.parametrize("free", ["100", "unknown"])
def test_too_little_room_is_said_before_anything_stops(server, script, args, free):
    """A snapshot and its unpacked copy must fit, or going back is not
    possible. Not knowing the free room is not the same as having it."""
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    out = _deploy(server, *args, script=script, FAKE_FREE_KB=free)
    assert out.returncode == 1
    assert "room" in out.stderr and "Nothing was stopped" in out.stderr
    assert not any(" stop " in f"{c} " or "ops drain" in c for c in _calls(server.parent))
    assert "STONKS_IMAGE_TAG=v1.0.0" in (server / ".env").read_text(encoding="utf-8")


@needs_bash
@pytest.mark.parametrize(
    ("script", "args"), [("deploy.sh", ["v1.1.0"]), ("rollback.sh", ["--with-data"])]
)
def test_two_scripts_never_work_on_the_data_at_once(server, script, args):
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    (server.parent / "docker.log.stonks-data-folder").mkdir()  # another one runs
    out = _deploy(server, *args, script=script)
    assert out.returncode == 1 and "Nothing was stopped" in out.stderr
    assert _read(_data(server)) == LIVE
    assert not any(" stop " in f"{c} " for c in _calls(server.parent))


def _tool(server: Path, call: str, **fake: str) -> subprocess.CompletedProcess:
    """Call one function of lib.sh on the server."""
    root = server.parent
    return subprocess.run(
        [BASH, "-c", f'. "$1"; {call}', "lib", str(server / "scripts" / "lib.sh")],
        env={
            "PATH": f"{root / 'bin'}:/usr/bin:/bin",
            "DEPLOY_DIR": str(server),
            "FAKE_LOG": str(root / "docker.log"),
            **fake,
        },
        capture_output=True,
        text=True,
        check=False,
    )


@needs_bash
def test_the_room_counts_what_a_snapshot_holds(server):
    """Twice the data without the backups and what earlier restores set
    aside. A file with two names is stored once."""
    data = _data(server)
    _write(data, {"pre-restore-20260101T000000Z/lake.duckdb": b"x" * 5_000_000})
    (data / "lab_snapshots").mkdir()
    (data / "lab_snapshots" / "lake.duckdb").hardlink_to(data / "lake.duckdb")
    needed, free = map(int, _tool(server, "data_tool room").stdout.split())
    size = sum(len(body) for body in REPLACED.values())
    assert 2 * size <= needed * 1024 <= 2 * size + 20_000
    assert free > 0


@needs_bash
def test_a_snapshot_leaves_out_what_an_earlier_restore_set_aside(server):
    _write(_data(server), {"pre-restore-20260101T000000Z/lake.duckdb": b"old"})
    # Half a snapshot that a crash left behind goes away with the next one.
    (server.parent / "srv" / "snapshots" / "pre-v1-x.tar.gz.partial").write_bytes(b"half")
    out = _tool(server, "snapshot_create now")
    assert out.returncode == 0, out.stderr
    assert _snapshots(server) == ["now.tar.gz"]
    with tarfile.open(server.parent / "srv" / "snapshots" / "now.tar.gz") as tar:
        files = {m.name.removeprefix("./") for m in tar.getmembers() if m.isfile()}
    assert files == set(REPLACED)


#: Renames of one restore: the unpacked folder, 4 old entries, the folder
#: they are in, 2 new entries.
RENAMES = 8


@needs_bash
@pytest.mark.parametrize("at", range(1, RENAMES + 1))
def test_a_helper_that_dies_during_the_swap_never_mixes_old_and_new(server, at):
    """The container dies before any one of the renames and the script goes
    on. The data is all old or all new, and the answer says which."""
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    out = _tool(server, f"snapshot_restore {OLD_SNAPSHOT}", FAKE_CRASH_AT=str(at))
    data = _data(server)
    if out.returncode == 0:
        assert _read(data) == {**OLDER, **BACKUPS} and _set_aside(data) == [REPLACED]
        assert "restored " in out.stderr
    else:
        assert out.returncode == 1
        assert _read(data) == LIVE and _set_aside(data) == []
        assert "restored " not in out.stderr.replace("not restored", "")
    assert not (data / ".restore").exists()
    # The old data goes back until all of it is safe aside.
    assert (out.returncode == 0) == (at > 6)


@needs_bash
def test_a_restore_has_the_renames_the_crash_test_counts(server):
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    out = _tool(server, f"snapshot_restore {OLD_SNAPSHOT}", FAKE_CRASH_AT="99")
    assert out.returncode == 0, out.stderr
    assert (server.parent / "docker.log.renames").stat().st_size == RENAMES


@needs_bash
@pytest.mark.parametrize(
    ("script", "args"), [("deploy.sh", ["v1.1.0"]), ("rollback.sh", ["v0.9.0"])]
)
@pytest.mark.parametrize("at", [3, 6, 7, 8])
def test_the_next_run_clears_up_a_restore_the_server_did_not_survive(server, script, args, at):
    """The whole server stops during the swap. The next deploy or rollback
    makes the data whole before it starts anything on it."""
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    crash = _tool(server, f"data_tool restore {OLD_SNAPSHOT} T1", FAKE_CRASH_AT=str(at))
    data = _data(server)
    assert crash.returncode != 0 and (data / ".restore").exists()
    out = _deploy(server, *args, script=script)
    assert out.returncode == 0, out.stderr
    assert not (data / ".restore").exists()
    assert _read(data) == ({**OLDER, **BACKUPS} if at > 6 else LIVE)


@needs_bash
def test_undoing_a_restore_survives_a_crash_too(server):
    """The old data is back and the unpacked copy is half deleted. What is
    left of that copy must never look like data to put in place."""
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    _tool(server, f"data_tool restore {OLD_SNAPSHOT} T1", FAKE_CRASH_AT="3")
    assert _tool(server, "data_whole", FAKE_CRASH_RM="1").returncode == 1
    assert (_data(server) / ".restore").exists()
    out = _tool(server, "data_whole")
    assert out.returncode == 0, out.stderr
    assert _read(_data(server)) == LIVE


def _nightly_backup(server: Path, **fake: str) -> subprocess.CompletedProcess:
    """The cold copy: the api is down, so the script copies /data itself and
    starts the writers afterwards."""
    (server / "backup.env").write_text("RESTIC_REPOSITORY=s3:x\nRESTIC_PASSWORD=pw\n")
    root = server.parent
    return subprocess.run(
        [BASH, str(server / "backup" / "backup.sh")],
        env={
            "PATH": f"{root / 'bin'}:/usr/bin:/bin",
            "FAKE_LOG": str(root / "docker.log"),
            "FAKE_API_DOWN": "1",
            **fake,
        },
        capture_output=True,
        text=True,
        check=False,
    )


@needs_bash
def test_the_nightly_backup_makes_the_data_whole_before_it_starts_the_app(server):
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    _tool(server, f"data_tool restore {OLD_SNAPSHOT} T1", FAKE_CRASH_AT="6")
    out = _nightly_backup(server)
    assert out.returncode == 0, out.stderr
    assert _read(_data(server)) == LIVE
    calls = _calls(server.parent)
    settle = next(i for i, c in enumerate(calls) if c.endswith(" settle"))
    assert settle < next(i for i, c in enumerate(calls) if " start api" in c)


@needs_bash
def test_the_nightly_backup_never_starts_the_app_on_half_the_data(server):
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    _tool(server, f"data_tool restore {OLD_SNAPSHOT} T1", FAKE_CRASH_AT="6")
    _write(_data(server), {"state.sqlite": b"made by hand"})
    out = _nightly_backup(server)
    assert out.returncode == 1 and "deploy-failed.md" in out.stderr
    calls = _calls(server.parent)
    assert not any(" start api" in c or "restic backup" in c for c in calls)


@needs_bash
@pytest.mark.parametrize(
    ("script", "args"), [("deploy.sh", ["v1.1.0"]), ("rollback.sh", ["v0.9.0"])]
)
def test_files_made_after_a_crash_are_never_overwritten(server, script, args):
    """Somebody started the app by hand between the crash and the next run,
    so there are two state stores. A person has to choose."""
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    _tool(server, f"data_tool restore {OLD_SNAPSHOT} T1", FAKE_CRASH_AT="6")
    data = _data(server)
    _write(data, {"state.sqlite": b"made by hand"})
    out = _deploy(server, *args, script=script)
    assert out.returncode == 1
    assert "deploy-failed.md" in out.stderr
    assert (data / "state.sqlite").read_bytes() == b"made by hand"
    assert (data / ".restore" / "old" / "state.sqlite").read_bytes() == LIVE["state.sqlite"]
    assert not any(" stop " in f"{c} " or " up " in f"{c} " for c in _calls(server.parent))


@needs_bash
def test_rollback_never_starts_on_a_data_folder_that_is_gone(server):
    """The data disk is not mounted, for example. An empty folder in its
    place would look like a new install."""
    data = _data(server)
    shutil.rmtree(data)
    out = _deploy(server, "v0.9.0", script="rollback.sh")
    assert out.returncode == 1 and "no data folder" in out.stderr
    assert not data.exists()
    assert not any(" stop " in f"{c} " or " up " in f"{c} " for c in _calls(server.parent))


@needs_bash
def test_nothing_starts_on_a_data_folder_that_is_not_whole(server):
    """The migration failed, the snapshot went half way in and the rest
    cannot be put in place."""
    stuck = 'mkdir -p "$FAKE_DATA/.restore/old" && echo x >"$FAKE_DATA/.restore/old/lake.duckdb"'
    out = _deploy(server, "v1.1.0", FAKE_DB_INIT=f"{stuck} && exit 1", FAKE_DATA=str(_data(server)))
    assert out.returncode == 1
    assert "nothing was started" in out.stderr and "rolled back" not in out.stderr
    assert not any(" up " in f"{c} " for c in _calls(server.parent))
    assert "STONKS_IMAGE_TAG=v1.0.0" in (server / ".env").read_text(encoding="utf-8")


def _disaster_restore(server: Path, **fake: str) -> subprocess.CompletedProcess:
    root = server.parent
    return subprocess.run(
        [BASH, str(server / "backup" / "restore.sh")],
        env={"PATH": f"{root / 'bin'}:/usr/bin:/bin", "FAKE_LOG": str(root / "docker.log"), **fake},
        input="RESTORE\n",
        capture_output=True,
        text=True,
        check=False,
    )


@needs_bash
def test_a_disaster_restore_needs_its_local_copy_first(server):
    out = _disaster_restore(server, FAKE_TAR="czf")
    assert out.returncode == 1 and "nothing was restored" in out.stderr
    assert not any("restore-snapshot" in c for c in _calls(server.parent))
    assert _snapshots(server) == []


@needs_bash
def test_a_disaster_restore_checks_the_room_before_it_stops_the_app(server):
    out = _disaster_restore(server, FAKE_FREE_KB="100")
    assert out.returncode == 1 and "Nothing was stopped" in out.stderr
    assert not any(" stop " in f"{c} " for c in _calls(server.parent))


@needs_bash
def test_a_disaster_restore_runs_after_a_complete_copy(server):
    out = _disaster_restore(server, FAKE_BROKEN="")
    assert out.returncode == 0, out.stderr
    calls = _calls(server.parent)
    snapshot = next(i for i, c in enumerate(calls) if "data-folder.sh" in c and " snapshot " in c)
    assert snapshot < next(i for i, c in enumerate(calls) if "restore-snapshot" in c)
    (name,) = _snapshots(server)
    assert name.startswith("before-restore-")
