"""The image release source and the container rehearsal (REQ-OPS-CD-64,
CD-65): pull ``sha-<sha>``, keep only the digest, check the commit and the
attestation, and rehearse on a scratch volume with no secret."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stonks.autodeploy.contract import ReleasePointer
from stonks.autodeploy.http import HttpUnavailable
from stonks.autodeploy.rehearsal_container import ContainerRehearsal
from stonks.autodeploy.release import BuildFailed, CommitDetails
from stonks.autodeploy.release_image import ImageReleaseSource, repo_digest
from stonks.autodeploy.runner_compose import WslDocker
from stonks.autodeploy.settings import DeploySettings
from stonks.autodeploy.system import RunResult

from .fakes import FakeClock, FakeHttp, FakeShell, json_response

SHA = "b" * 40
DIGEST = "sha256:" + "2" * 64
REPO = "ghcr.io/sleousis/stonks"
TAG = f"{REPO}:sha-{SHA}"


class Mirror:
    def __init__(self) -> None:
        self.listed: list[tuple[str, str]] = []

    def details(self, sha: str) -> CommitDetails:
        return CommitDetails(sha=sha, title="Ship it", pr=170, committed_at=None)

    def list_files(self, sha: str, folder: str) -> list[str]:
        self.listed.append((sha, folder))
        if folder.endswith("migrations_sqlite"):
            return [f"{folder}/001_init.sql", f"{folder}/090_more.sql", f"{folder}/__init__.py"]
        return [f"{folder}/001_init.sql", f"{folder}/README.md"]


def _inspect_answer(digest: str = DIGEST, built_from: str = SHA) -> RunResult:
    digests = json.dumps([f"{REPO}@{digest}", f"other.io/x@sha256:{'9' * 64}"])
    env = json.dumps(["PATH=/app/.venv/bin", f"STONKS_GIT_SHA={built_from}"])
    return RunResult(0, f"{digests}|{env}\n", "")


def _source(tmp_path: Path, shell: FakeShell, **settings) -> ImageReleaseSource:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    s = DeploySettings(runner="compose", **settings)
    return ImageReleaseSource(
        home=home,
        mirror=Mirror(),  # type: ignore[arg-type]
        shell=shell,
        clock=FakeClock(),
        settings=s,
        docker=WslDocker(shell, s),
    )


def _good_shell() -> FakeShell:
    shell = FakeShell()
    shell.on(lambda a: "inspect" in a, _inspect_answer())
    return shell


def test_repo_digest_picks_the_configured_repository() -> None:
    assert repo_digest([f"other/x@{DIGEST}", f"{REPO.upper()}@{DIGEST}"], REPO) == DIGEST
    assert repo_digest([f"{REPO}@sha256:short"], REPO) is None


def test_build_pulls_checks_attests_and_records_the_digest(tmp_path: Path) -> None:
    shell = _good_shell()
    source = _source(tmp_path, shell)
    info = source.build(SHA)
    assert info.digest == DIGEST and info.image == REPO and info.pr == 170
    assert info.migrations.state == ["001_init", "090_more", "__init__"]
    assert info.migrations.lake == ["001_init"]
    commands = shell.commands()
    assert commands[0][-4:] == ["docker", "pull", "--quiet", TAG]
    assert "image" in commands[1] and "inspect" in commands[1]
    assert commands[2] == [
        "gh",
        "attestation",
        "verify",
        f"oci://{REPO}@{DIGEST}",
        "--owner",
        "sleousis",
    ]
    # Recorded: the next deploy of the same sha pulls nothing.
    assert source.build(SHA) == info
    assert len(shell.commands()) == 3
    pointer = source.pointer(info)
    assert pointer.image_ref() == f"{TAG}@{DIGEST}"
    assert pointer.digest == DIGEST


def test_image_built_from_another_commit_is_refused(tmp_path: Path) -> None:
    shell = FakeShell()
    shell.on(lambda a: "inspect" in a, _inspect_answer(built_from="c" * 40))
    with pytest.raises(BuildFailed, match="built from ccccccc"):
        _source(tmp_path, shell).build(SHA)
    assert not (tmp_path / "home" / "images" / f"{SHA}.json").exists()


def test_missing_image_is_a_failed_build(tmp_path: Path) -> None:
    shell = FakeShell()
    shell.on(lambda a: "pull" in a, RunResult(1, "", "manifest unknown"))
    with pytest.raises(BuildFailed, match="could not be pulled"):
        _source(tmp_path, shell).build(SHA)


def test_image_without_a_registry_digest_is_refused(tmp_path: Path) -> None:
    shell = FakeShell()
    shell.on(
        lambda a: "inspect" in a,
        RunResult(0, f'[]|["STONKS_GIT_SHA={SHA}"]', ""),
    )
    with pytest.raises(BuildFailed, match="no registry digest"):
        _source(tmp_path, shell).build(SHA)


def test_failed_attestation_is_refused_unless_turned_off(tmp_path: Path) -> None:
    shell = _good_shell()
    shell.on(lambda a: a[0] == "gh", RunResult(1, "", "no attestations found"))
    with pytest.raises(BuildFailed, match="attestation"):
        _source(tmp_path, shell).build(SHA)
    off = _good_shell()
    info = _source(tmp_path / "off", off, image_attestation="off").build(SHA)
    assert info.digest == DIGEST
    assert not any(c[0] == "gh" for c in off.commands())


def test_short_sha_is_refused_before_any_pull(tmp_path: Path) -> None:
    shell = FakeShell()
    with pytest.raises(BuildFailed):
        _source(tmp_path, shell).build("abc1234")
    assert shell.commands() == []


def test_prune_keeps_newest_and_named(tmp_path: Path) -> None:
    shell = _good_shell()
    source = _source(tmp_path, shell)
    shas = ["1" * 40, "2" * 40, "3" * 40, "4" * 40]
    for i, sha in enumerate(shas):
        shell.rules.insert(
            0, (lambda a: "inspect" in a, lambda *a, s=sha, **k: _inspect_answer(built_from=s))
        )
        source.clock.advance(60 * (i + 1))  # type: ignore[attr-defined]
        source.build(sha)
    removed = source.prune({shas[0]}, keep_count=2)
    assert removed == [shas[1]]
    assert source.built(shas[0]) is not None and source.built(shas[1]) is None
    rm = [c for c in shell.commands() if "rm" in c]
    assert rm and rm[-1][-1] == f"{REPO}@{DIGEST}"


# ---- the container rehearsal --------------------------------------------------------


def _rehearsal(tmp_path: Path, shell: FakeShell, http: FakeHttp) -> ContainerRehearsal:
    source = _source(tmp_path, _good_shell())
    source.build(SHA)
    s = DeploySettings(runner="compose")
    return ContainerRehearsal(
        docker=WslDocker(shell, s),
        source=source,
        clock=FakeClock(),
        http=http,
        backups_dir=s.compose_backups_dir,
        port=58011,
        timeout_seconds=10,
    )


def _docker(args: list[str]) -> list[str]:
    return args[args.index("docker") :]


def test_rehearsal_runs_the_digest_on_a_scratch_volume_without_secrets(tmp_path: Path) -> None:
    shell = FakeShell()
    shell.on(lambda a: "python" in a, RunResult(0, "copied\n", ""))
    http = FakeHttp()
    http.on("GET", "http://127.0.0.1:", json_response(200, {"rehearsal_sha": SHA}))
    result = _rehearsal(tmp_path, shell, http).run(Path("ignored"), SHA)
    assert result.ok and result.used_backup
    commands = [_docker(a) for a in shell.commands()]
    name = f"stonks-rehearsal-{SHA[:12]}"
    ref = f"{TAG}@{DIGEST}"
    assert commands[0] == ["docker", "volume", "create", name]
    copy, init, serve = commands[1], commands[2], commands[3]
    assert f"{name}:/data" in copy and "/srv/stonks/data/backups:/backups:ro" in copy
    assert ref in copy and ref in init and ref in serve
    assert init[-3:] == ["stonks", "db", "init"]
    assert "127.0.0.1:58011:8000" in serve or any(x.startswith("127.0.0.1:") for x in serve)
    for args in (init, serve):
        assert "STONKS_REHEARSAL=1" in args and "STONKS_BACKFILL_IN_APP=false" in args
    for args in commands:
        # No env file, no live data folder, no live volume.
        assert "--env-file" not in args
        assert not any(x.startswith("/srv/stonks/data:") for x in args)
    # Always cleaned up: stop (with a grace, never a kill), rm, volume rm.
    assert commands[-3:] == [
        ["docker", "stop", "-t", "30", name],
        ["docker", "rm", name],
        ["docker", "volume", "rm", name],
    ]


def test_rehearsal_fails_on_a_failed_migration_and_still_cleans_up(tmp_path: Path) -> None:
    shell = FakeShell()
    shell.on(lambda a: "init" in a, RunResult(1, "", "090_more: no such column"))
    result = _rehearsal(tmp_path, shell, FakeHttp()).run(Path("x"), SHA)
    assert not result.ok and "090_more" in (result.reason or "")
    assert _docker(shell.commands()[-1])[:3] == ["docker", "volume", "rm"]


def test_rehearsal_refuses_another_process_on_the_port(tmp_path: Path) -> None:
    shell = FakeShell()
    http = FakeHttp()
    http.on("GET", "http://127.0.0.1:", json_response(200, {"rehearsal_sha": "c" * 40}))
    result = _rehearsal(tmp_path, shell, http).run(Path("x"), SHA)
    assert not result.ok and "another process" in (result.reason or "")


def test_rehearsal_times_out(tmp_path: Path) -> None:
    shell = FakeShell()
    http = FakeHttp()
    http.on("GET", "http://127.0.0.1:", HttpUnavailable("refused"))
    result = _rehearsal(tmp_path, shell, http).run(Path("x"), SHA)
    assert not result.ok and "within 10 s" in (result.reason or "")


def test_rehearsal_needs_a_verified_image(tmp_path: Path) -> None:
    shell = FakeShell()
    rehearsal = _rehearsal(tmp_path, shell, FakeHttp())
    result = rehearsal.run(Path("x"), "c" * 40)
    assert not result.ok and "no verified image" in (result.reason or "")
    assert shell.commands() == []


def test_pointer_without_image_has_no_ref() -> None:
    assert ReleasePointer(sha=SHA, path="C:/releases/x").image_ref() is None
