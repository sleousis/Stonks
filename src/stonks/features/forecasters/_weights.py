"""Where a pretrained model's weights sit on this machine, and which
revision they are (REQ-ADV-FCAST-9, REQ-ADV-FCAST-16).

Reads the Hugging Face cache layout directly (``models--org--name`` with
``refs/<branch>`` and ``snapshots/<sha>``), so asking never imports a model
package and never touches the network. A ``model_id`` that is a local
folder is its own cache: its revision is a digest of its file names and
sizes.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

__all__ = ["cached_revision", "hub_cache_dir", "weights_cached"]

_SHA = re.compile(r"^[0-9a-f]{40}$")


def hub_cache_dir() -> Path:
    """The Hugging Face hub cache: ``HF_HUB_CACHE``, else ``HF_HOME/hub``,
    else ``~/.cache/huggingface/hub``."""
    explicit = os.environ.get("HF_HUB_CACHE") or os.environ.get("HUGGINGFACE_HUB_CACHE")
    if explicit:
        return Path(explicit)
    home = os.environ.get("HF_HOME")
    if home:
        return Path(home) / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def _folder_digest(folder: Path) -> str:
    h = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        h.update(path.relative_to(folder).as_posix().encode())
        h.update(str(path.stat().st_size).encode())
    return "local-" + h.hexdigest()[:16]


def cached_revision(
    model_id: str, revision: str | None = None, *, cache: Path | None = None
) -> str | None:
    """The commit of ``model_id``'s weights in the local cache (``revision``
    a commit or a branch, default ``main``), or ``None`` when they are not
    there. Never raises: an unreadable cache reads as missing."""
    try:
        folder = Path(model_id)
        if folder.is_dir():
            return _folder_digest(folder)
        repo = (cache or hub_cache_dir()) / ("models--" + model_id.replace("/", "--"))
        wanted = revision or "main"
        if _SHA.match(wanted):
            sha = wanted
        else:
            ref = repo / "refs" / wanted
            if not ref.is_file():
                return None
            sha = ref.read_text(encoding="utf-8").strip()
        return sha if (repo / "snapshots" / sha).is_dir() else None
    except (OSError, ValueError):
        return None


def weights_cached(
    model_id: str, revision: str | None = None, *, cache: Path | None = None
) -> bool:
    """True when ``model_id`` (at ``revision``) can load with no download."""
    return cached_revision(model_id, revision, cache=cache) is not None
