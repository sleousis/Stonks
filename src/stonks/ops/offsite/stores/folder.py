"""``folder``: objects as files under a folder, for a mounted USB disk or a
network share (and the hermetic tests).

An unplugged disk or an unmounted share leaves no folder, or an empty one on
this disk. So a copy goes only into a folder ``stonks backup offsite setup``
marked with :data:`~stonks.ops.offsite.store.READY_FILE`, and a folder that
is gone, or empty and unmarked, is an error."""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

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

    @contextmanager
    def _errors(self, what: str) -> Iterator[None]:
        try:
            yield
        except OSError as exc:
            raise ObjectStoreError(f"{what} failed at {self.describe()}: {exc}") from exc

    def _marked(self) -> bool:
        return (self.root / READY_FILE).is_file()

    def setup(self) -> None:
        with self._errors("setup"):
            self.root.mkdir(parents=True, exist_ok=True)
            (self.root / READY_FILE).touch()

    def upload(self, key: str, source: Path) -> None:
        dest = self._path(key)
        with self._errors("upload"):
            if not self._marked():
                raise not_ready(self.describe(), exists=self.root.is_dir())
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(f"{_TMP}{uuid.uuid4().hex}")
            try:
                shutil.copyfile(source, tmp)
                os.replace(tmp, dest)
            except OSError:
                with suppress(OSError):  # the first error says more
                    tmp.unlink(missing_ok=True)
                raise

    def download(self, key: str, dest: Path) -> None:
        src = self._path(key)
        with self._errors("download"):
            if not src.is_file():
                raise ObjectStoreError(f"no object {key!r} under {self.root}")
            shutil.copyfile(src, dest)

    def list(self, prefix: str) -> list[ObjectInfo]:
        with self._errors("list"):
            if not self.root.is_dir():
                raise not_ready(self.describe(), exists=False)
            marked = self._marked()
            found = []
            for path in self.root.rglob("*"):
                if path.name.startswith(_TMP) or path.name == READY_FILE or not path.is_file():
                    continue
                stat = path.stat()
                key = path.relative_to(self.root).as_posix()
                found.append(
                    ObjectInfo(key, stat.st_size, datetime.fromtimestamp(stat.st_mtime, UTC))
                )
        # Copies from before the marker can still be read back.
        if not found and not marked:
            raise not_ready(self.describe(), exists=True)
        return sorted((o for o in found if o.key.startswith(prefix)), key=lambda o: o.key)

    def delete(self, key: str) -> None:
        with self._errors("delete"):
            self._path(key).unlink(missing_ok=True)

    def describe(self) -> str:
        return f"folder {self.root}"
