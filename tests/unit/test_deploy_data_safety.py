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

from tests.unit.test_deploy_lib import BASH, LIB, _calls, _deploy, _index, _server, needs_bash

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

#: The server stops while the restore reads the archive through, before it
#: unpacks anything.
FAKE_GUNZIP = r"""#!/usr/bin/env bash
if [ -n "${FAKE_CRASH_CHECK:-}" ]; then
	kill -9 "$PPID"
	exit 137
fi
PATH=/usr/bin:/bin exec gunzip "$@"
"""

#: Says how much room is free, in KB.
FAKE_DF = r"""#!/usr/bin/env bash
[ -n "${FAKE_FREE_KB:-}" ] || PATH=/usr/bin:/bin exec df "$@"
printf 'Filesystem 1024-blocks Used Available Capacity Mounted\nx 1 1 %s 1%% /x\n' "$FAKE_FREE_KB"
"""

LIVE = {
    "lake.duckdb": b"lake " * 60_000,
    "lake.duckdb.wal": b"last bars",
    "state.sqlite": b"orders " * 30_000,
    "state.sqlite-wal": b"last orders",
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
    fakes = {"tar": FAKE_TAR, "mv": FAKE_MV, "rm": FAKE_RM, "df": FAKE_DF, "gunzip": FAKE_GUNZIP}
    for name, body in fakes.items():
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


OLDER = {
    "lake.duckdb": b"older lake",
    "state.sqlite": b"older state",
    "state.sqlite-wal": b"older orders",
}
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


#: What the safety step of the real image needs: the unpacked state DB beside
#: the live one that still holds what happened since the snapshot.
SEES_BOTH = (
    'grep -q older "$FAKE_DATA/.restore/unpacking/state.sqlite"'
    ' && grep -q orders "$FAKE_DATA/state.sqlite"'
)


@needs_bash
def test_rollback_with_data_makes_the_state_safe_before_it_is_live(server):
    """The version that starts next runs the step every restore runs, on the
    unpacked copy, and only then is it put in place and started."""
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    out = _deploy(
        server,
        "--with-data",
        script="rollback.sh",
        FAKE_SECURE=SEES_BOTH,
        FAKE_DATA=str(_data(server)),
    )
    assert out.returncode == 0, out.stderr
    calls = _calls(server.parent)
    at = calls.index("secure-tag v0.9.0")
    paths = "--state /data/.restore/unpacking/state.sqlite --replaced /data/state.sqlite"
    assert paths in calls[at - 1]
    # Files of an account deleted since leave the copy that goes live.
    assert "--data-dir /data/.restore/unpacking " in calls[at - 1]
    assert _index(calls, " up -d") > at


@needs_bash
def test_a_failed_deploy_makes_the_state_safe_before_the_old_version_starts(server):
    out = _deploy(server, "v1.1.0", FAKE_DB_INIT=BAD_MIGRATION, FAKE_DATA=str(_data(server)))
    assert "rolled back to v1.0.0" in out.stderr
    calls = _calls(server.parent)
    assert _index(calls, "secure-tag v1.0.0") < _index(calls, " up -d")


@needs_bash
def test_a_snapshot_that_cannot_be_made_safe_is_not_put_back(server):
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    out = _deploy(server, "--with-data", script="rollback.sh", FAKE_SECURE="exit 1")
    assert out.returncode == 1
    assert "could not make the state DB" in out.stderr
    assert _read(_data(server)) == LIVE and _set_aside(_data(server)) == []
    calls = _calls(server.parent)
    assert any(" start api" in c for c in calls) and not any(" up -d" in c for c in calls)


@needs_bash
def test_a_crash_before_the_state_is_safe_leaves_the_old_data(server):
    """The server stops between the unpack and the swap. The next run puts
    nothing in place that did not go through the step."""
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    assert _tool(server, f"data_tool unpack {OLD_SNAPSHOT}").stdout.strip() == "state"
    (server.parent / "docker.log.stopped").touch()
    out = _tool(server, "data_ready")
    assert out.returncode == 0 and "the snapshot was NOT put back" in out.stderr
    assert _read(_data(server)) == LIVE and not (_data(server) / ".restore").exists()


@needs_bash
def test_a_version_without_the_step_is_refused_before_anything_stops(server):
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    out = _deploy(server, "--with-data", script="rollback.sh", FAKE_NO_SECURE="1")
    assert out.returncode == 1 and "nothing was stopped" in out.stderr
    assert not any(" stop " in f"{c} " or "ops drain" in c for c in _calls(server.parent))


@needs_bash
def test_a_snapshot_without_a_state_db_has_nothing_to_make_safe(server):
    _snapshot_of(server, OLD_SNAPSHOT, {"lake.duckdb": b"older lake"})
    out = _tool(server, f"snapshot_restore {OLD_SNAPSHOT}", FAKE_SECURE="exit 1")
    assert out.returncode == 0, out.stderr
    assert "holds no state DB" in out.stderr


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
def test_rollback_starts_nothing_when_nothing_ran(server):
    """After a deploy that was cut short, the containers may be of the version
    that failed, not of the one in .deployed-tag."""
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    (server.parent / "docker.log.stopped").touch()
    out = _deploy(server, "--with-data", script="rollback.sh", FAKE_TAR="czf")
    assert out.returncode == 1 and "nothing was started" in out.stderr
    assert _read(_data(server)) == LIVE
    assert not any(" start " in c or " up " in f"{c} " for c in _calls(server.parent))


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


#: Renames of one restore: the unpacked folder, every old entry, the folder
#: they are in, every new entry. The old side files leave before the stores.
OLD_ENTRIES = len({name.split("/")[0] for name in REPLACED})
OLD_ASIDE = 1 + OLD_ENTRIES + 1
RENAMES = OLD_ASIDE + len(OLDER)
OLD_SIDES_ASIDE = 1 + 2 + 1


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
    assert (out.returncode == 0) == (at > OLD_ASIDE)


@needs_bash
def test_a_restore_has_the_renames_the_crash_test_counts(server):
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    out = _tool(server, f"snapshot_restore {OLD_SNAPSHOT}", FAKE_CRASH_AT="99")
    assert out.returncode == 0, out.stderr
    assert (server.parent / "docker.log.renames").stat().st_size == RENAMES


def _crash(server: Path, at: int = 0, **fake: str) -> Path:
    """The whole server stops during a restore, before rename number `at`.
    Nothing runs afterwards."""
    _snapshot_of(server, OLD_SNAPSHOT, OLDER)
    fake = fake or {"FAKE_CRASH_AT": str(at)}
    crash = _tool(server, f"data_tool unpack {OLD_SNAPSHOT} && data_tool swap T1", **fake)
    data = _data(server)
    assert crash.returncode != 0 and (data / ".restore").exists()
    (server.parent / "docker.log.stopped").touch()
    return data


@needs_bash
@pytest.mark.parametrize("at", range(1, RENAMES + 1))
def test_a_crash_never_leaves_a_log_beside_the_wrong_store(server, at):
    """SQLite and DuckDB replay a write-ahead log over whatever store lies
    beside it. So at no moment is one there without its own store."""
    data = _crash(server, at)
    for log, store in {
        "lake.duckdb.wal": "lake.duckdb",
        "state.sqlite-wal": "state.sqlite",
    }.items():
        if (data / log).exists():
            side = next(s for s in (LIVE, OLDER) if s.get(log) == (data / log).read_bytes())
            assert (data / store).read_bytes() == side[store]


@needs_bash
@pytest.mark.parametrize(
    ("script", "args"), [("deploy.sh", ["v1.1.0"]), ("rollback.sh", ["v0.9.0"])]
)
@pytest.mark.parametrize("at", [3, OLD_ASIDE, OLD_ASIDE + 1, RENAMES])
def test_the_next_run_clears_up_a_restore_the_server_did_not_survive(server, script, args, at):
    """The next deploy or rollback makes the data whole before it starts
    anything on it, and tells how the earlier restore ended."""
    data = _crash(server, at)
    out = _deploy(server, *args, script=script)
    assert out.returncode == 0, out.stderr
    assert not (data / ".restore").exists()
    finished = at > OLD_ASIDE
    assert _read(data) == ({**OLDER, **BACKUPS} if finished else LIVE)
    assert (
        "warning: an earlier restore was cut short and is complete now" in out.stderr
    ) == finished
    assert ("the snapshot was NOT put back" in out.stderr) == (not finished)


@needs_bash
def test_undoing_a_restore_survives_a_crash_too(server):
    """The old data is back and the unpacked copy is half deleted. What is
    left of that copy must never look like data to put in place."""
    data = _crash(server, 3)
    assert _tool(server, "data_ready", FAKE_CRASH_RM="1").returncode == 1
    assert (data / ".restore").exists()
    out = _tool(server, "data_ready")
    assert out.returncode == 0, out.stderr
    assert _read(data) == LIVE
    assert "error: " in out.stderr and "the snapshot was NOT put back" in out.stderr


def _nightly_backup(server: Path, **fake: str) -> subprocess.CompletedProcess:
    (server / "backup.env").write_text("RESTIC_REPOSITORY=s3:x\nRESTIC_PASSWORD=pw\n")
    root = server.parent
    return subprocess.run(
        [BASH, str(server / "backup" / "backup.sh")],
        env={"PATH": f"{root / 'bin'}:/usr/bin:/bin", "FAKE_LOG": str(root / "docker.log"), **fake},
        capture_output=True,
        text=True,
        check=False,
    )


def _tree(folder: Path) -> dict[str, bytes | None]:
    """Everything in the folder, with what a restore left behind."""
    return {
        str(p.relative_to(folder)): p.read_bytes() if p.is_file() else None
        for p in folder.rglob("*")
    }


@needs_bash
@pytest.mark.parametrize("ran", [True, False])
def test_the_cold_backup_starts_the_app_only_if_it_stopped_it(server, ran):
    """After a deploy that was cut short nothing runs, and the containers may
    be of the version that failed. The data is still copied."""
    if not ran:
        (server.parent / "docker.log.stopped").touch()
    out = _nightly_backup(server, FAKE_API_DOWN="1")
    assert out.returncode == 0, out.stderr
    calls = _calls(server.parent)
    assert any("restic backup" in c and c.endswith(" /data") for c in calls)
    assert any(" stop api" in c for c in calls) == ran
    assert any(" start api" in c for c in calls) == ran


@needs_bash
@pytest.mark.parametrize(
    "crash",
    [{"FAKE_CRASH_CHECK": "1"}, *({"FAKE_CRASH_AT": str(at)} for at in (1, 3, OLD_ASIDE, RENAMES))],
    ids=lambda crash: "-".join(crash.values()),
)
def test_the_nightly_backup_never_goes_on_after_a_cut_short_restore(server, crash):
    """The failed version's containers are the ones that exist. Starting them
    would drop the rollback without a word, so a person has to go on. It says
    so every night, not only the first."""
    data = _crash(server, **crash)
    before = _tree(data)
    for _night in range(2):
        out = _nightly_backup(server)
        assert out.returncode == 1
        assert "error: the data folder is missing or a restore of it is unfinished" in out.stderr
        assert "deploy-failed.md" in out.stderr
    assert _tree(data) == before
    calls = _calls(server.parent)
    assert not any(" start " in c or " up " in f"{c} " or "restic backup" in c for c in calls)


@needs_bash
def test_the_nightly_backup_tells_when_the_app_runs_on_half_restored_data(server):
    """Somebody started the app by hand. Its own backup is still taken."""
    _crash(server, OLD_ASIDE)
    (server.parent / "docker.log.stopped").unlink()
    out = _nightly_backup(server)
    assert out.returncode == 0, out.stderr
    assert "error: the data folder is missing or a restore of it is unfinished" in out.stderr
    assert any("restic backup" in c and "/data/backups" in c for c in _calls(server.parent))


#: What an app that was started by hand on a folder without stores makes.
BY_HAND = {
    "lake.duckdb": b"empty lake",
    "state.sqlite": b"empty state",
    "state.sqlite-wal": b"first sign-in",
    "state.sqlite-shm": b"index",
}


@needs_bash
@pytest.mark.parametrize(
    ("script", "args"), [("deploy.sh", ["v1.1.0"]), ("rollback.sh", ["v0.9.0"])]
)
def test_files_made_after_a_crash_are_never_overwritten(server, script, args):
    """Somebody started the app by hand between the crash and the next run,
    so there are two state stores. A person has to choose."""
    data = _crash(server, OLD_ASIDE)
    _write(data, BY_HAND)
    before = _tree(data)
    out = _deploy(server, *args, script=script)
    assert out.returncode == 1
    assert "deploy-failed.md" in out.stderr
    assert _tree(data) == before
    assert not any(" stop " in f"{c} " or " up " in f"{c} " for c in _calls(server.parent))


@needs_bash
@pytest.mark.parametrize("at", [OLD_ASIDE, OLD_ASIDE + 1])
def test_a_store_never_goes_back_beside_the_log_of_another_one(server, at):
    """The recovery in docs/runbooks/deploy-failed.md, section 5. Moving only
    the store that is in the way is not enough: the log it left behind would
    be replayed over the real one."""
    data = _crash(server, at)
    _write(data, BY_HAND)
    after_crash = server.parent / "after-crash"
    after_crash.mkdir()

    out = _tool(server, "data_ready")
    assert out.returncode == 1
    named = {line.rpartition(": ")[2] for line in out.stderr.splitlines() if "in the way" in line}
    assert named == set(BY_HAND)

    for name in ("state.sqlite", "lake.duckdb"):
        shutil.move(data / name, after_crash)
    before = _tree(data)
    out = _tool(server, "data_ready")
    assert out.returncode == 1 and "in the way in the data folder: state.sqlite-wal" in out.stderr
    assert _tree(data) == before, "nothing moves until everything can"

    for name in named - {"state.sqlite", "lake.duckdb"}:
        shutil.move(data / name, after_crash)
    out = _tool(server, "data_ready")
    assert out.returncode == 0, out.stderr
    assert _read(data) == (LIVE if at == OLD_ASIDE else {**OLDER, **BACKUPS})


@needs_bash
def test_a_store_that_went_on_without_its_log_does_not_get_it_back(server):
    """The crash came between a log and its store, and the app was started by
    hand on the store alone. The old log no longer fits it."""
    data = _crash(server, OLD_SIDES_ASIDE)
    assert not (data / "state.sqlite-wal").exists()
    _write(data, {"state.sqlite": b"went on"})
    before = _tree(data)
    out = _tool(server, "data_ready")
    assert out.returncode == 1
    assert (
        "state.sqlite in the data folder was used without .restore/old/state.sqlite-wal"
        in out.stderr
    )
    assert "lake.duckdb in the data folder was used" not in out.stderr
    assert _tree(data) == before


@needs_bash
def test_the_log_of_a_store_that_was_not_kept_does_not_go_to_the_new_one(server):
    """The person keeps the store made after the crash and moves only the old
    store away, not its log."""
    data = _crash(server, OLD_ASIDE)
    _write(data, {"state.sqlite": b"made after the crash"})
    (data / ".restore" / "old" / "state.sqlite").unlink()
    out = _tool(server, "data_ready")
    assert out.returncode == 1 and "no longer belong together" in out.stderr
    assert (data / "state.sqlite").read_bytes() == b"made after the crash"
    assert not (data / "state.sqlite-wal").exists()


@needs_bash
@pytest.mark.parametrize("fake", [{}, {"FAKE_PS_FAIL": "1"}], ids=["app runs", "docker silent"])
def test_nothing_moves_under_a_running_app(server, fake):
    data = _crash(server, 3)
    (server.parent / "docker.log.stopped").unlink()
    before = _tree(data)
    out = _deploy(server, "v1.1.0", **fake)
    assert out.returncode == 1 and "docker compose stop" in out.stderr
    assert _tree(data) == before
    assert not any(" stop " in f"{c} " for c in _calls(server.parent))


@needs_bash
def test_a_rollback_names_the_version_before_the_data_goes_back(server):
    """A crash in the middle must not leave .env at the version that failed,
    since the next `docker compose up` starts what it names."""
    seen = 'grep IMAGE_TAG "$FAKE_LOG_DIR/deploy/.env" >"$FAKE_LOG_DIR/tag-at-restore"'
    tar = server.parent / "bin" / "tar"
    tar.write_text(tar.read_text().replace("PATH=/usr", f'[ "$1" != xzf ] || {seen}\nPATH=/usr', 1))
    out = _deploy(
        server,
        "v1.1.0",
        FAKE_DB_INIT=BAD_MIGRATION,
        FAKE_DATA=str(_data(server)),
        FAKE_LOG_DIR=str(server.parent),
    )
    assert "rolled back to v1.0.0" in out.stderr
    assert (server.parent / "tag-at-restore").read_text().strip() == "STONKS_IMAGE_TAG=v1.0.0"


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
