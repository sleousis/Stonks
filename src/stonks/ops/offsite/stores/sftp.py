"""``sftp``: objects as files under a folder on a server reached over SSH
(a NAS, a second PC, a rented storage box), through ``paramiko``. No
``paramiko`` type leaves this module.

The password, or the passphrase of ``sftp_key_file``, comes from
``STONKS_OFFSITE_SFTP_PASSWORD`` only, never TOML. The server's host key
must already be in ``known_hosts``: an unknown or changed key is refused,
never added, so a server that pretends to be yours gets nothing. What goes
up is encrypted before it leaves the machine (``file_crypto``), like every
store.

``stonks backup offsite setup`` makes the folder on the server and marks it.
A folder that is gone, or empty and unmarked (a volume the server did not
mount), is an error, and a copy goes only into a marked one.

An upload writes ``<key>.uploading-<random>`` and renames it into place, so
a broken connection never leaves something that looks like a backup.
Install the extra: ``uv sync --extra sftp``.
"""

from __future__ import annotations

import contextlib
import posixpath
import stat
import tempfile
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast

from stonks.ops.offsite.store import (
    READY_FILE,
    ObjectInfo,
    ObjectStore,
    ObjectStoreError,
    not_ready,
    register_store,
)

if TYPE_CHECKING:
    from stonks.ops.config import OffsiteConfig

PASSWORD_ENV = "STONKS_OFFSITE_SFTP_PASSWORD"

_TMP = ".uploading-"
_TIMEOUT = 30.0


class SftpClient(Protocol):
    """The part of ``paramiko.SFTPClient`` the store uses (a seam for tests)."""

    def put(self, localpath: str, remotepath: str) -> Any: ...

    def get(self, remotepath: str, localpath: str) -> Any: ...

    def listdir_attr(self, path: str = ".") -> list[Any]: ...

    def stat(self, path: str) -> Any: ...

    def mkdir(self, path: str, mode: int = 0o777) -> Any: ...

    def remove(self, path: str) -> Any: ...

    def posix_rename(self, oldpath: str, newpath: str) -> Any: ...

    def rename(self, oldpath: str, newpath: str) -> Any: ...

    def close(self) -> Any: ...


@register_store("sftp")
class SftpObjectStore(ObjectStore):
    def __init__(
        self,
        connect: Callable[[], SftpClient],
        root: str,
        *,
        where: str = "sftp server",
    ) -> None:
        """``connect`` opens a fresh session for one operation (a long gap
        between nightly runs drops idle connections, so none is kept)."""
        self._connect = connect
        self.root = root.rstrip("/") or "/"
        self._where = where

    @classmethod
    def from_config(cls, config: OffsiteConfig, environ: Mapping[str, str]) -> SftpObjectStore:
        if not config.sftp_host or not config.sftp_user:
            raise ObjectStoreError("[backup.offsite] store 'sftp' needs sftp_host and sftp_user")
        password = (environ.get(PASSWORD_ENV) or "").strip() or None
        if config.sftp_key_file is None and password is None:
            raise ObjectStoreError(
                f"set {PASSWORD_ENV} in the environment or .env, or sftp_key_file in "
                "[backup.offsite]"
            )
        known = config.sftp_known_hosts or Path.home() / ".ssh" / "known_hosts"
        host, port, user = config.sftp_host, config.sftp_port, config.sftp_user
        key_file = config.sftp_key_file

        def connect() -> SftpClient:
            return _paramiko_session(
                host, port, user, password=password, key_file=key_file, known_hosts=known
            )

        where = f"sftp {user}@{host}:{port}"
        return cls(connect, config.sftp_dir, where=where)

    # ---- one session per operation ------------------------------------------------

    def _run(self, what: str, fn: Callable[[SftpClient], Any]) -> Any:
        try:
            client = self._connect()
        except ObjectStoreError:
            raise
        except Exception as exc:  # never the password: the class name only
            raise ObjectStoreError(
                f"{what} failed: cannot reach {self.describe()} ({type(exc).__name__})"
            ) from None
        try:
            return fn(client)
        except ObjectStoreError:
            raise
        except Exception as exc:
            raise ObjectStoreError(
                f"{what} failed at {self.describe()}: {type(exc).__name__}: {exc}"
            ) from None
        finally:
            with contextlib.suppress(Exception):  # a session that is gone already
                client.close()

    def _path(self, key: str) -> str:
        parts = key.split("/")
        if not key or any(p in ("", ".", "..") for p in parts):
            raise ObjectStoreError(f"bad object key {key!r}")
        return posixpath.join(self.root, *parts)

    # ---- the store ----------------------------------------------------------------

    def setup(self) -> None:
        marker = posixpath.join(self.root, READY_FILE)

        def go(client: SftpClient) -> None:
            _makedirs(client, self.root)
            if _exists(client, marker):
                return
            with tempfile.TemporaryDirectory(prefix="stonks-") as folder:
                empty = Path(folder) / "ready"
                empty.touch()
                client.put(str(empty), marker)

        self._run("setup", go)

    def upload(self, key: str, source: Path) -> None:
        dest = self._path(key)

        def go(client: SftpClient) -> None:
            if not _exists(client, posixpath.join(self.root, READY_FILE)):
                raise not_ready(self.describe(), exists=_exists(client, self.root))
            _makedirs(client, posixpath.dirname(dest))
            tmp = posixpath.join(posixpath.dirname(dest), f"{_TMP}{uuid.uuid4().hex}")
            try:
                client.put(str(source), tmp)
                try:
                    client.posix_rename(tmp, dest)
                except OSError:
                    # A server without the OpenSSH rename extension: the
                    # plain rename refuses an existing name, so clear it.
                    with contextlib.suppress(FileNotFoundError):
                        client.remove(dest)
                    client.rename(tmp, dest)
            except BaseException:
                with contextlib.suppress(Exception):  # it never got there
                    client.remove(tmp)
                raise

        self._run("upload", go)

    def download(self, key: str, dest: Path) -> None:
        src = self._path(key)

        def go(client: SftpClient) -> None:
            try:
                client.stat(src)
            except FileNotFoundError:
                raise ObjectStoreError(f"no object {key!r} at {self.describe()}") from None
            client.get(src, str(dest))

        self._run("download", go)

    def list(self, prefix: str) -> list[ObjectInfo]:
        def go(client: SftpClient) -> list[ObjectInfo]:
            try:
                names = [entry.filename for entry in client.listdir_attr(self.root)]
            except FileNotFoundError:
                raise not_ready(self.describe(), exists=False) from None
            # Copies from before the marker can still be read back.
            if not names:
                raise not_ready(self.describe(), exists=True)
            out: list[ObjectInfo] = []
            _walk(client, self.root, "", prefix, out)
            return sorted(out, key=lambda o: o.key)

        return self._run("list", go)

    def delete(self, key: str) -> None:
        path = self._path(key)

        def go(client: SftpClient) -> None:
            with contextlib.suppress(FileNotFoundError):
                client.remove(path)

        self._run("delete", go)

    def describe(self) -> str:
        return f"{self._where} {self.root}"


def _exists(client: SftpClient, path: str) -> bool:
    try:
        client.stat(path)
    except FileNotFoundError:
        return False
    return True


def _makedirs(client: SftpClient, folder: str) -> None:
    missing: list[str] = []
    while folder not in ("", "/", "."):
        try:
            client.stat(folder)
            break
        except FileNotFoundError:
            missing.append(folder)
            folder = posixpath.dirname(folder)
    for path in reversed(missing):
        client.mkdir(path, 0o700)


def _walk(client: SftpClient, folder: str, rel: str, prefix: str, out: list[ObjectInfo]) -> None:
    try:
        entries = client.listdir_attr(folder)
    except FileNotFoundError:
        return
    for entry in entries:
        name = entry.filename
        key = f"{rel}{name}"
        mode = entry.st_mode or 0
        if stat.S_ISDIR(mode):
            # only folders that can hold a key under the prefix
            if prefix.startswith(f"{key}/") or key.startswith(prefix) or not prefix:
                _walk(client, posixpath.join(folder, name), f"{key}/", prefix, out)
        elif not name.startswith(_TMP) and name != READY_FILE and key.startswith(prefix):
            mtime = entry.st_mtime
            modified = datetime.fromtimestamp(mtime, UTC) if mtime is not None else None
            out.append(ObjectInfo(key, int(entry.st_size or 0), modified))


def _paramiko_session(
    host: str,
    port: int,
    user: str,
    *,
    password: str | None,
    key_file: Path | None,
    known_hosts: Path,
) -> SftpClient:  # pragma: no cover - needs a real SSH server
    try:
        import paramiko
    except ImportError:
        raise ObjectStoreError("the sftp store needs paramiko: run uv sync --extra sftp") from None
    ssh = paramiko.SSHClient()
    if not known_hosts.is_file():
        raise ObjectStoreError(
            f"no known_hosts file at {known_hosts}: connect once with ssh to {host} "
            "and check its key, or set sftp_known_hosts"
        )
    ssh.load_host_keys(str(known_hosts))
    ssh.set_missing_host_key_policy(paramiko.RejectPolicy())
    try:
        ssh.connect(
            host,
            port=port,
            username=user,
            password=password if key_file is None else None,
            key_filename=str(key_file) if key_file is not None else None,
            passphrase=password if key_file is not None else None,
            timeout=_TIMEOUT,
            banner_timeout=_TIMEOUT,
            auth_timeout=_TIMEOUT,
            allow_agent=False,
            look_for_keys=False,
        )
    except Exception as exc:  # a refused key, a timeout, no route: never the password
        ssh.close()
        raise ObjectStoreError(
            f"cannot sign in to sftp {user}@{host}:{port} ({type(exc).__name__})"
        ) from None
    sftp = ssh.open_sftp()
    channel = sftp.get_channel()
    if channel is not None:
        channel.settimeout(_TIMEOUT * 4)
    return cast("SftpClient", _Session(ssh, sftp))


class _Session:  # pragma: no cover - wraps a real connection
    """An SFTP client that closes its SSH connection with it."""

    def __init__(self, ssh: Any, sftp: Any) -> None:
        self._ssh = ssh
        self._sftp = sftp

    def __getattr__(self, name: str) -> Any:
        return getattr(self._sftp, name)

    def close(self) -> None:
        try:
            self._sftp.close()
        finally:
            self._ssh.close()
