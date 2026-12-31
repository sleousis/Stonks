"""The ``sftp`` object store (REQ-OPS-BAK-14) against a fake SFTP client
over a local folder: no network, no SSH server, no paramiko."""

from __future__ import annotations

import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path

import pytest

from stonks.ops.config import OffsiteConfig
from stonks.ops.offsite.store import ObjectStoreError, open_store, store_names
from stonks.ops.offsite.stores.sftp import PASSWORD_ENV, SftpObjectStore
from stonks.ops.offsite.target import OffsiteTarget
from stonks.security.crypto import generate_key
from stonks.security.file_crypto import BACKUP_KEYS_ENV, backup_keyring_from_env


@dataclass
class _Attr:
    filename: str
    st_mode: int
    st_size: int
    st_mtime: float


class FakeSftp:
    """``paramiko.SFTPClient``'s calls over a local folder that stands for
    the server's root ``/``."""

    def __init__(self, disk: Path, log: list[str]) -> None:
        self.disk = disk
        self.log = log
        self.closed = False
        self.fail_put = False

    def _local(self, remote: str) -> Path:
        assert remote.startswith("/"), remote
        return self.disk.joinpath(*[p for p in remote.split("/") if p])

    def put(self, localpath: str, remotepath: str) -> None:
        self.log.append(f"put {remotepath}")
        target = self._local(remotepath)
        if not target.parent.is_dir():
            raise FileNotFoundError(remotepath)
        shutil.copyfile(localpath, target)
        if self.fail_put:
            raise OSError("connection dropped")

    def get(self, remotepath: str, localpath: str) -> None:
        shutil.copyfile(self._local(remotepath), localpath)

    def listdir_attr(self, path: str = ".") -> list[_Attr]:
        folder = self._local(path)
        if not folder.is_dir():
            raise FileNotFoundError(path)
        out = []
        for child in folder.iterdir():
            st = child.stat()
            mode = stat.S_IFDIR if child.is_dir() else stat.S_IFREG
            out.append(_Attr(child.name, mode, st.st_size, st.st_mtime))
        return out

    def stat(self, path: str):
        local = self._local(path)
        if not local.exists():
            raise FileNotFoundError(path)
        return local.stat()

    def mkdir(self, path: str, mode: int = 0o777) -> None:
        self.log.append(f"mkdir {path}")
        self._local(path).mkdir()

    def remove(self, path: str) -> None:
        local = self._local(path)
        if not local.is_file():
            raise FileNotFoundError(path)
        local.unlink()

    def posix_rename(self, oldpath: str, newpath: str) -> None:
        self.log.append(f"rename {oldpath} -> {newpath}")
        os.replace(self._local(oldpath), self._local(newpath))

    def rename(self, oldpath: str, newpath: str) -> None:
        self.log.append(f"plain rename {oldpath} -> {newpath}")
        if self._local(newpath).exists():
            raise OSError("exists")
        os.rename(self._local(oldpath), self._local(newpath))

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def server(tmp_path):
    disk = tmp_path / "server"
    disk.mkdir()
    log: list[str] = []
    sessions: list[FakeSftp] = []

    def connect() -> FakeSftp:
        session = FakeSftp(disk, log)
        sessions.append(session)
        return session

    store = SftpObjectStore(connect, "/home/backup/stonks-backups", where="sftp test@nas:22")
    store.setup()
    log.clear()
    return store, disk, log, sessions


def _file(tmp_path: Path, body: bytes = b"sealed" * 100) -> Path:
    src = tmp_path / "a.bin"
    src.write_bytes(body)
    return src


def test_the_sftp_store_is_registered():
    assert "sftp" in store_names()


def test_upload_list_download_delete(server, tmp_path):
    store, disk, log, sessions = server
    src = _file(tmp_path)
    store.upload("stonks/a.tar.sbk", src)
    store.upload("other/b.tar.sbk", src)

    [obj] = store.list("stonks/")
    assert obj.key == "stonks/a.tar.sbk" and obj.size == 600
    assert obj.modified is not None
    assert (disk / "home/backup/stonks-backups/stonks/a.tar.sbk").is_file()

    back = tmp_path / "back.bin"
    store.download("stonks/a.tar.sbk", back)
    assert back.read_bytes() == src.read_bytes()

    store.delete("stonks/a.tar.sbk")
    store.delete("stonks/a.tar.sbk")  # gone already: no error
    assert store.list("stonks/") == []
    # One session per operation, each closed.
    assert sessions and all(s.closed for s in sessions)


def test_an_upload_lands_whole_by_a_rename(server, tmp_path):
    store, _disk, log, _ = server
    store.upload("stonks/a.tar.sbk", _file(tmp_path))
    put = next(line for line in log if line.startswith("put "))
    assert ".uploading-" in put
    assert any(line.endswith("-> /home/backup/stonks-backups/stonks/a.tar.sbk") for line in log)
    # the folders on the way were made, owner only
    assert "mkdir /home/backup/stonks-backups/stonks" in log


def test_a_broken_upload_leaves_nothing_that_looks_like_a_backup(server, tmp_path):
    store, disk, _log, sessions = server
    store.upload("stonks/seed.tar.sbk", _file(tmp_path))  # makes the folder

    real_connect = store._connect

    def failing():
        session = real_connect()
        session.fail_put = True
        return session

    store._connect = failing
    with pytest.raises(ObjectStoreError, match="upload failed"):
        store.upload("stonks/b.tar.sbk", _file(tmp_path))
    folder = disk / "home/backup/stonks-backups/stonks"
    assert sorted(p.name for p in folder.iterdir()) == ["seed.tar.sbk"]
    assert all(s.closed for s in sessions)


def test_half_uploaded_files_are_not_listed(server, tmp_path):
    store, disk, _log, _ = server
    store.upload("stonks/a.tar.sbk", _file(tmp_path))
    (disk / "home/backup/stonks-backups/stonks/.uploading-abc").write_bytes(b"x")
    assert [o.key for o in store.list("stonks/")] == ["stonks/a.tar.sbk"]


def test_listing_an_empty_server_is_empty(server):
    store, *_ = server
    assert store.list("stonks/") == []


def test_a_missing_object_and_a_bad_key_are_refused(server, tmp_path):
    store, *_ = server
    with pytest.raises(ObjectStoreError, match="no object"):
        store.download("stonks/missing.tar.sbk", tmp_path / "x")
    with pytest.raises(ObjectStoreError, match="bad object key"):
        store.upload("../escape", _file(tmp_path))


def test_an_unreachable_server_never_shows_the_password(tmp_path):
    def connect():
        raise ConnectionRefusedError("s3cr3t-pass refused")

    store = SftpObjectStore(connect, "/b", where="sftp test@nas:22")
    with pytest.raises(ObjectStoreError) as info:
        store.list("stonks/")
    assert "s3cr3t" not in str(info.value)
    assert "cannot reach sftp test@nas:22" in str(info.value)


def test_encrypted_backups_go_through_the_sftp_store(server, tmp_path):
    store, disk, _log, _ = server
    env = {BACKUP_KEYS_ENV: f"b1:{generate_key()}"}
    target = OffsiteTarget(store, prefix="stonks/", keyring=backup_keyring_from_env(env))
    backup = tmp_path / "stonks-20261215T050000Z"
    backup.mkdir()
    (backup / "manifest.json").write_text(
        '{"id": "stonks-20261215T050000Z", "created_at": "2026-12-15T05:00:00+00:00", "files": []}'
    )
    (backup / "secret.txt").write_text("the plain text")
    ref = target.put(backup)
    assert ref.id == "stonks-20261215T050000Z"
    [stored] = list((disk / "home/backup/stonks-backups/stonks").iterdir())
    assert b"the plain text" not in stored.read_bytes()
    assert [r.id for r in target.list()] == [ref.id]
    back = target.fetch(ref.id, tmp_path / "work")
    assert (back / "secret.txt").read_text() == "the plain text"


# ---- settings ---------------------------------------------------------------------


def test_enabled_sftp_needs_a_host_and_a_user():
    with pytest.raises(ValueError, match="sftp_host and sftp_user"):
        OffsiteConfig(enabled=True, store="sftp", sftp_host="nas.local")


def test_the_password_comes_from_the_environment_only(tmp_path):
    cfg = OffsiteConfig(enabled=True, store="sftp", sftp_host="nas.local", sftp_user="backup")
    with pytest.raises(ObjectStoreError, match=PASSWORD_ENV):
        open_store(cfg, {})
    store = open_store(cfg, {PASSWORD_ENV: "pw"})
    assert isinstance(store, SftpObjectStore)
    assert store.describe() == "sftp backup@nas.local:22 stonks-backups"
    assert "pw" not in store.describe()


def test_a_key_file_needs_no_password(tmp_path):
    cfg = OffsiteConfig(
        enabled=True,
        store="sftp",
        sftp_host="nas.local",
        sftp_user="backup",
        sftp_key_file=tmp_path / "id_ed25519",
        sftp_dir="/srv/stonks",
    )
    store = open_store(cfg, {})
    assert isinstance(store, SftpObjectStore)
    assert store.root == "/srv/stonks"


def test_a_server_without_the_openssh_rename_still_gets_whole_files(server, tmp_path):
    store, disk, log, _ = server
    store.upload("stonks/a.tar.sbk", _file(tmp_path, b"old"))
    real_connect = store._connect

    def no_posix():
        session = real_connect()

        def refuse(old: str, new: str) -> None:
            raise OSError("Operation unsupported")

        session.posix_rename = refuse
        return session

    store._connect = no_posix
    store.upload("stonks/a.tar.sbk", _file(tmp_path, b"new"))
    assert (disk / "home/backup/stonks-backups/stonks/a.tar.sbk").read_bytes() == b"new"
    assert any(line.startswith("plain rename") for line in log)
