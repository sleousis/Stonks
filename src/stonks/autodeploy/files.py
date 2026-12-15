"""Plain files in the deploy home: atomic JSON, append-only JSON lines and a
delete that never follows a link (REQ-OPS-CD-37)."""

from __future__ import annotations

import json
import os
import shutil
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

M = TypeVar("M", bound=BaseModel)


def write_json(path: Path, data: BaseModel | dict) -> None:
    """Write to a temp file and rename over the target, so a reader never
    sees half a file and a crash leaves the old one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (
        data.model_dump_json(indent=2)
        if isinstance(data, BaseModel)
        else json.dumps(data, indent=2, default=str)
    )
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def read_model[M: BaseModel](path: Path, model: type[M]) -> M | None:
    """The file as ``model``, or ``None`` when missing or unreadable."""
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValidationError, ValueError):
        return None


def read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def append_line(path: Path, data: BaseModel | dict) -> None:
    """Append one JSON line and flush it to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    line = data.model_dump_json() if isinstance(data, BaseModel) else json.dumps(data, default=str)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def read_lines[M: BaseModel](path: Path, model: type[M]) -> Iterator[M]:
    """Every valid line; a torn last line (crash mid-write) is skipped."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return
    for raw in text.splitlines():
        if not raw.strip():
            continue
        try:
            yield model.model_validate_json(raw)
        except (ValidationError, ValueError):
            continue


def is_link(path: Path) -> bool:
    """A symlink or a junction (a reparse point on Windows)."""
    if path.is_symlink():
        return True
    try:
        attrs = getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def links_in_home(home: Path) -> list[Path]:
    """Links in the deploy home's own layout (REQ-OPS-CD-37): the home
    itself, its pointers, history and folders, and the entries one level
    inside those folders (``releases/<sha>``, ``control/inbox``). The inside
    of a release is its own business: a virtualenv may hold links. Empty
    when everything is a plain file or folder."""
    if is_link(home):
        return [home]
    found: list[Path] = []
    try:
        entries = sorted(home.iterdir())
    except OSError:
        return found
    for entry in entries:
        if is_link(entry):
            found.append(entry)
            continue
        if not entry.is_dir():
            continue
        try:
            found.extend(child for child in sorted(entry.iterdir()) if is_link(child))
        except OSError:
            continue
    return found


class UnsafeDelete(RuntimeError):
    """A delete outside its root or through a link was refused."""


def remove_tree(path: Path, root: Path) -> None:
    """Delete ``path`` only when it sits strictly inside ``root`` and is not
    a link itself. Links inside it are removed first without following them
    (a recursive delete could follow a junction into a live folder).
    Read-only files are made writable first."""
    if is_link(path):
        raise UnsafeDelete(f"{path} is a link")
    resolved = path.resolve()
    base = root.resolve()
    if resolved == base or base not in resolved.parents:
        raise UnsafeDelete(f"{path} is not inside {root}")
    links: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        for name in list(dirnames):
            if is_link(Path(dirpath) / name):
                links.append(Path(dirpath) / name)
                dirnames.remove(name)
        links.extend(Path(dirpath) / n for n in filenames if is_link(Path(dirpath) / n))
    for link in links:
        try:
            os.rmdir(link)  # a junction or a directory symlink: the link only
        except OSError:
            os.unlink(link)

    def _writable(func, target, _exc) -> None:
        os.chmod(target, stat.S_IWRITE)
        func(target)

    shutil.rmtree(path, onexc=_writable)
