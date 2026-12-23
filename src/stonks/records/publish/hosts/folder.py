"""The ``folder`` host: public files in a folder that a static web host
serves (a mounted bucket, a synced folder, a web server's own directory).

Each record has its own folder inside it. A file is written beside the old
one and moved over it, so a reader never meets half a page.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

from stonks.records.publish.hosts import PublicHost, PublicHostError, register_host
from stonks.records.settings import PublishSettings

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

    def put(self, slug: str, files: Mapping[str, bytes]) -> None:
        for name in (slug, *files):
            if not _SAFE.fullmatch(name):
                raise PublicHostError(f"{name!r} is not a safe file name")
        if not self._root.is_dir():
            # never made here: a missing folder is an unmounted disk or a typo
            raise PublicHostError("the folder for public files does not exist")
        target = self._root / slug
        try:
            target.mkdir(exist_ok=True)
            for name, content in files.items():
                part = target / f"{name}.part"
                part.write_bytes(content)
                os.replace(part, target / name)
            for old in target.iterdir():
                if old.is_file() and old.name not in files:
                    old.unlink()
        except OSError as exc:
            raise PublicHostError(f"the public files could not be written ({exc})") from exc
