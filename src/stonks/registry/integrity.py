"""The hash of a stored artifact bundle (REQ-STRAT-REG-18, SR 11-7).

One sha256 over every file of the bundle: its path inside the folder and
its bytes. The registry writes it to the state DB beside the strategy or
the model version, so a change on disk alone never matches.

Two things at the top of the folder are left out:

- ``meta.json`` describes the bundle and no load reads it. The lab adds its
  provenance to it after the registration.
- ``versions/`` holds the later model versions, and each has its own hash.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

__all__ = ["UNHASHED", "bundle_sha256"]

#: Top-level names of a bundle that the hash leaves out (module doc).
UNHASHED = frozenset({"meta.json", "versions"})


def bundle_sha256(folder: str | Path) -> str | None:
    """The hash of the bundle in ``folder``, ``None`` when there is no such
    folder. The same files give the same hash on every system."""
    root = Path(folder)
    if not root.is_dir():
        return None
    files = {
        path.relative_to(root).as_posix(): path
        for path in root.rglob("*")
        if path.is_file() and path.relative_to(root).parts[0] not in UNHASHED
    }
    total = hashlib.sha256()
    for name in sorted(files):
        with files[name].open("rb") as handle:
            content = hashlib.file_digest(handle, "sha256").hexdigest()
        total.update(f"{content}  {name}\n".encode())
    return total.hexdigest()
