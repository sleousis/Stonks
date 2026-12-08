"""Backups in an object store, encrypted: the off-machine
:class:`~stonks.ops.backup.BackupTarget` (REQ-OPS-BAK-13).

One backup is one object ``<prefix><backup id>.tar.sbk``: the backup folder
as a tar stream, sealed chunk by chunk with the backup key
(:mod:`stonks.security.file_crypto`). Neither the tar nor the plaintext is
ever written to disk on the way up, so a large lake needs only the space
of its sealed copy. The object name carries the backup id and so its
time; nothing else about the install is in the clear.
"""

from __future__ import annotations

import re
import shutil
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from stonks.ops.backup import (
    _ID_RE,
    BackupError,
    BackupRef,
    BackupTarget,
    Cancel,
    read_manifest,
)
from stonks.ops.offsite.store import ObjectStore, ObjectStoreError
from stonks.security.crypto import KeyRing
from stonks.security.file_crypto import DecryptingReader, EncryptingWriter, FileCryptoError

SUFFIX = ".tar.sbk"
_STAMP = re.compile(r"^stonks-(\d{8}T\d{6})Z")


def backup_time(backup_id: str) -> datetime:
    """The UTC time in a backup id (``stonks-20261206T050000Z``)."""
    match = _STAMP.match(backup_id)
    if not match:
        raise BackupError(f"not a backup id: {backup_id!r}")
    return datetime.strptime(match.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=UTC)


class OffsiteTarget(BackupTarget):
    """Encrypted backups in ``store`` under ``prefix``. ``keyring`` is
    needed to put and fetch; listing and deleting work without it."""

    def __init__(
        self,
        store: ObjectStore,
        *,
        prefix: str = "",
        keyring: KeyRing | None = None,
        chunk_size: int | None = None,
    ) -> None:
        self.store = store
        self.prefix = prefix
        self._keyring = keyring
        self._chunk = chunk_size

    def _key(self, backup_id: str) -> str:
        if not _ID_RE.match(backup_id):
            raise BackupError(f"not a backup id: {backup_id!r}")
        return f"{self.prefix}{backup_id}{SUFFIX}"

    def _ring(self) -> KeyRing:
        if self._keyring is None:
            raise BackupError("no backup key: set STONKS_BACKUP_KEYS")
        return self._keyring

    def _crypto_kwargs(self) -> dict[str, int]:
        return {} if self._chunk is None else {"chunk_size": self._chunk}

    def put(self, local: Path) -> BackupRef:
        local = Path(local)
        manifest = read_manifest(local)
        backup_id = manifest.get("id") or local.name
        key = self._key(backup_id)
        ring = self._ring()
        with tempfile.TemporaryDirectory(prefix="stonks-offsite-") as tmp:
            sealed = Path(tmp) / f"{backup_id}{SUFFIX}"
            with open(sealed, "wb") as sink:
                writer = EncryptingWriter(sink, ring, **self._crypto_kwargs())
                with tarfile.open(fileobj=writer, mode="w|") as tar:  # type: ignore[arg-type]
                    tar.add(local, arcname=backup_id)
                writer.close()
            try:
                self.store.upload(key, sealed)
            except ObjectStoreError as exc:
                raise BackupError(str(exc)) from exc
        return BackupRef(id=backup_id, created_at=backup_time(backup_id))

    def list(self) -> list[BackupRef]:
        try:
            objects = self.store.list(self.prefix)
        except ObjectStoreError as exc:
            raise BackupError(str(exc)) from exc
        refs = []
        for obj in objects:
            name = obj.key[len(self.prefix) :]
            if not name.endswith(SUFFIX):
                continue
            backup_id = name[: -len(SUFFIX)]
            if _ID_RE.match(backup_id):
                refs.append(BackupRef(id=backup_id, created_at=backup_time(backup_id)))
        return sorted(refs, key=lambda r: (r.created_at, r.id), reverse=True)

    def fetch(self, backup_id: str, workdir: Path | None = None) -> Path:
        """Download, check and unpack the backup into ``workdir`` (a new
        temporary folder by default); returns the backup folder in it."""
        key = self._key(backup_id)
        ring = self._ring()
        root = Path(workdir) if workdir is not None else Path(tempfile.mkdtemp(prefix="stonks-"))
        root.mkdir(parents=True, exist_ok=True)
        dest = root / backup_id
        if dest.exists():
            raise BackupError(f"{dest} already exists")
        sealed = root / f"{backup_id}{SUFFIX}.download"
        staging = root / f"{backup_id}.unpacking"
        try:
            try:
                self.store.download(key, sealed)
            except ObjectStoreError as exc:
                raise BackupError(str(exc)) from exc
            staging.mkdir()
            with open(sealed, "rb") as source:
                reader = DecryptingReader(source, ring, **self._crypto_kwargs())
                with tarfile.open(fileobj=reader, mode="r|") as tar:  # type: ignore[arg-type]
                    tar.extractall(staging, filter="data")
            unpacked = staging / backup_id
            if not (unpacked / "manifest.json").is_file():
                raise BackupError(f"off-site object {key} holds no backup {backup_id}")
            unpacked.rename(dest)
        except FileCryptoError as exc:
            raise BackupError(f"off-site object {key}: {exc}") from exc
        except tarfile.TarError as exc:
            raise BackupError(f"off-site object {key} is not a backup archive: {exc}") from exc
        finally:
            sealed.unlink(missing_ok=True)
            shutil.rmtree(staging, ignore_errors=True)
        return dest

    def delete(self, backup_id: str, *, cancel: Cancel | None = None) -> None:
        try:
            self.store.delete(self._key(backup_id))
        except ObjectStoreError as exc:
            raise BackupError(str(exc)) from exc
