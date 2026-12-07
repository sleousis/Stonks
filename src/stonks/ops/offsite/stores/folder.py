"""``folder``: objects as files under a folder, for a mounted USB disk or a
network share (and the hermetic tests)."""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from stonks.ops.offsite.store import ObjectInfo, ObjectStore, ObjectStoreError, register_store

if TYPE_CHECKING:
    from stonks.ops.config import OffsiteConfig

_TMP = ".uploading-"


@register_store("folder")
class FolderObjectStore(ObjectStore):
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    @classmethod
    def from_config(cls, config: OffsiteConfig, environ: Mapping[str, str]) -> FolderObjectStore:
        if config.path is None:
            raise ObjectStoreError("[backup.offsite] store 'folder' needs a path")
        return cls(config.path)

    def _path(self, key: str) -> Path:
        parts = key.split("/")
        if not key or any(p in ("", ".", "..") for p in parts):
            raise ObjectStoreError(f"bad object key {key!r}")
        return self.root.joinpath(*parts)

    def upload(self, key: str, source: Path) -> None:
        dest = self._path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f"{_TMP}{uuid.uuid4().hex}")
        try:
            shutil.copyfile(source, tmp)
            os.replace(tmp, dest)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            raise ObjectStoreError(f"cannot write {dest}: {exc}") from exc

    def download(self, key: str, dest: Path) -> None:
        src = self._path(key)
        if not src.is_file():
            raise ObjectStoreError(f"no object {key!r} under {self.root}")
        shutil.copyfile(src, dest)

    def list(self, prefix: str) -> list[ObjectInfo]:
        if not self.root.is_dir():
            return []
        out = []
        for path in self.root.rglob("*"):
            if not path.is_file() or path.name.startswith(_TMP):
                continue
            key = path.relative_to(self.root).as_posix()
            if key.startswith(prefix):
                stat = path.stat()
                out.append(
                    ObjectInfo(key, stat.st_size, datetime.fromtimestamp(stat.st_mtime, UTC))
                )
        return sorted(out, key=lambda o: o.key)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def describe(self) -> str:
        return f"folder {self.root}"
