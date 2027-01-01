"""The ``folder`` host: public files in a folder that a static web host
serves (a mounted bucket, a synced folder, a web server's own directory).

Each record and each person's count has its own folder inside it. Every file is written beside the
old one first and then moved over it, so a reader never meets half a page.
When a step fails the folder gets back what it held before: a publish that
was refused leaves nothing public.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

from stonks.logging import get_logger
from stonks.records.publish.hosts import PublicHost, PublicHostError, register_host
from stonks.records.settings import PublishSettings

_log = get_logger("stonks.records.publish.folder")

#: Slugs and file names are ours, and still never leave the folder.
_SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


@register_host
class FolderHost(PublicHost):
    name = "folder"

    def __init__(self, root: Path) -> None:
        self._root = root

    @classmethod
    def from_settings(cls, settings: PublishSettings) -> FolderHost:
        if not settings.folder.strip():
            raise PublicHostError("no folder for public files is set ([records.publish] folder)")
        return cls(Path(settings.folder).expanduser())

    def put(self, folders: Mapping[str, Mapping[str, bytes]]) -> None:
        for name in (*folders, *(n for files in folders.values() for n in files)):
            if not _SAFE.fullmatch(name):
                raise PublicHostError(f"{name!r} is not a safe file name")
        if not self._root.is_dir():
            # never made here: a missing folder is an unmounted disk or a typo
            raise PublicHostError("the folder for public files does not exist")
        before: dict[Path, dict[str, bytes]] = {}
        try:
            for slug, files in folders.items():
                target = self._root / slug
                before[target] = (
                    {f.name: f.read_bytes() for f in target.iterdir() if f.is_file()}
                    if target.is_dir()
                    else {}
                )
                _write(target, files)
        except OSError as exc:
            for target, held in before.items():
                _put_back(target, held)
            # the raw error names a path on the server: for its log only
            _log.warning("records.publish_folder_failed", error=str(exc))
            raise PublicHostError(
                "the public files could not be written, an admin finds the reason in the server log"
            ) from exc


def _write(target: Path, files: Mapping[str, bytes]) -> None:
    if not files and not target.is_dir():
        return
    target.mkdir(exist_ok=True)
    for name, content in files.items():
        (target / f"{name}.part").write_bytes(content)
    for name in files:
        os.replace(target / f"{name}.part", target / name)
    for old in target.iterdir():
        if old.is_file() and old.name not in files:
            old.unlink()
    if not files:
        target.rmdir()


def _put_back(target: Path, before: Mapping[str, bytes]) -> None:
    """Give ``target`` the files it held, and take away what is new."""
    try:
        if not target.is_dir():
            if not before:
                return
            target.mkdir()
        for f in target.iterdir():
            if f.is_file() and f.name not in before:
                f.unlink()
        for name, content in before.items():
            if not (target / name).is_file() or (target / name).read_bytes() != content:
                (target / name).write_bytes(content)
        if not before:
            target.rmdir()
    except OSError as exc:
        _log.error("records.publish_folder_not_restored", error=str(exc))
