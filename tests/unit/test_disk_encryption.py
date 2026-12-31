"""The ``disk_encryption`` health check (REQ-QUAL-THR-3, threat T2)."""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from stonks.app.operations import OperationsService
from stonks.ops import disk_encryption as de
from stonks.ops.disk_encryption import DiskEncryptionWatch, disks_encrypted, linux_disk


def _service(tmp_path: Path) -> OperationsService:
    settings = SimpleNamespace(
        state=SimpleNamespace(path=tmp_path / "state.sqlite"),
        lake=SimpleNamespace(path=tmp_path / "lake.duckdb"),
    )
    return OperationsService(SimpleNamespace(settings=settings))  # type: ignore[arg-type]


def _check(tmp_path: Path, answer: bool | None):
    watch = DiskEncryptionWatch(read=lambda _: answer)
    service = _service(tmp_path)
    assert service.disk_checks(watch=watch) == []  # never waits for the disk
    watch.wait(5)
    return service.disk_checks(watch=watch)


def test_an_open_disk_warns_the_admins(tmp_path):
    [check] = _check(tmp_path, False)
    assert check.name == "disk_encryption"
    assert not check.ok and check.warning
    assert "not encrypted" in check.detail


def test_an_encrypted_disk_is_fine(tmp_path):
    [check] = _check(tmp_path, True)
    assert check.ok and not check.warning


def test_no_check_where_the_machine_cannot_tell(tmp_path):
    assert _check(tmp_path, None) == []


def test_only_admins_are_told(tmp_path, monkeypatch):
    service = _service(tmp_path)
    monkeypatch.setattr(de, "DISK_ENCRYPTION_WATCH", SimpleNamespace(latest=lambda _: False))
    monkeypatch.setattr(service, "signup_checks", list)
    monkeypatch.setattr(service, "mail_domain_checks", list)
    monkeypatch.setattr(service, "deploy_checks", list)
    seen: list[list[str]] = []
    monkeypatch.setattr(
        "stonks.app.operations.with_extra_checks",
        lambda view, checks: seen.append([c.name for c in checks]),
    )
    service._with_warnings(None, admin=False)  # type: ignore[arg-type]
    service._with_warnings(None, admin=True)  # type: ignore[arg-type]
    assert seen == [[], ["disk_encryption"]]


@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        ([True, True], True),
        ([True, False], False),
        ([None, False], False),
        ([True, None], None),
        ([], None),
    ],
)
def test_every_disk_has_to_say_yes(answers, expected):
    left = iter(answers)
    paths = [Path(f"disk{i}") for i in range(len(answers))]
    assert disks_encrypted(paths, lambda _: next(left)) is expected


def test_a_reader_that_fails_leaves_the_check_out(tmp_path):
    def broken(_):
        raise OSError("no shell")

    watch = DiskEncryptionWatch(read=broken)
    watch.latest([tmp_path])
    watch.wait(5)
    assert watch.latest([tmp_path]) is None


def test_files_on_one_disk_are_read_once(tmp_path):
    asked: list[Path] = []
    gate = threading.Event()

    def read(path):
        asked.append(path)
        gate.set()
        return True

    watch = DiskEncryptionWatch(read=read)
    watch.latest([tmp_path / "a.db", tmp_path / "b.db"])
    assert gate.wait(5)
    watch.wait(5)
    assert watch.latest([tmp_path / "a.db", tmp_path / "b.db"]) is True
    assert len(asked) == 1


@pytest.mark.parametrize(
    ("said", "expected"),
    [("1\n", True), ("2\n", False), ("3\n", False), ("5\n", False), ("0\n", None), ("", None)],
    ids=["on", "off", "encrypting", "suspended", "cannot", "nothing"],
)
def test_what_windows_says(monkeypatch, said, expected):
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(stdout=said)

    monkeypatch.setattr(subprocess, "run", run)
    path = SimpleNamespace(resolve=lambda: SimpleNamespace(drive="D:"))
    assert de.windows_disk(path) is expected  # type: ignore[arg-type]
    [(args, kwargs)] = calls
    assert "NameSpace('D:')" in args[-1]
    # no console window ever opens for it
    assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)


def test_a_network_share_is_not_asked(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("asked"))
    path = SimpleNamespace(resolve=lambda: SimpleNamespace(drive=r"\\nas\share"))
    assert de.windows_disk(path) is None  # type: ignore[arg-type]


@pytest.mark.skipif(os.name == "nt", reason="Linux device numbers")
def test_what_linux_says(tmp_path):
    device = os.stat(tmp_path).st_dev
    blocks = tmp_path / "block"
    disk = blocks / f"{os.major(device)}:{os.minor(device)}"
    assert linux_disk(tmp_path, blocks) is None
    (disk / "dm").mkdir(parents=True)
    (disk / "dm" / "uuid").write_text("LVM-abc\n", encoding="utf-8")
    assert linux_disk(tmp_path, blocks) is None  # a guest cannot see its host's disk
    under = disk / "slaves" / "dm-1" / "dm"
    under.mkdir(parents=True)
    (under / "uuid").write_text("CRYPT-LUKS2-abc\n", encoding="utf-8")
    assert linux_disk(tmp_path, blocks) is True
