"""What made a model version (REQ-STRAT-MODEL-16, P46).

A version's *lineage* is a small JSON record of the data and the code its
fit used, so a swap can be traced to both:

- ``data_hash``: the hash of the data fingerprint
  (``lab.manifest.data_fingerprint``), with its ``data_window``,
  ``interval`` and the number of ``tickers`` it covers;
- ``git_sha``, ``git_dirty``, ``source_hash``, ``stonks_version`` and
  ``uv_lock`` (the lock file's hash): the code identity.

The baseline takes it from the manifest its lab run stored in
``meta.json``. A retrain builds the same shape from a manifest-like record
of its own (``lifecycle.retrain``), so both read alike. ``stonks lab
verify`` can recompute the fingerprint from the manifest in the version's
``meta.json``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["lineage_from_manifest"]

#: The code identity keys copied as they are from a manifest.
_CODE_KEYS = ("git_sha", "git_dirty", "source_hash", "stonks_version")


def lineage_from_manifest(manifest: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The lineage of a lab manifest, ``None`` when it records neither data
    nor code."""
    if not isinstance(manifest, Mapping):
        return None
    out: dict[str, Any] = {}
    fingerprint = manifest.get("data_fingerprint")
    if isinstance(fingerprint, Mapping) and fingerprint.get("hash"):
        out["data_hash"] = str(fingerprint["hash"])
        window = fingerprint.get("window")
        out["data_window"] = [str(d) for d in window] if isinstance(window, list) else None
        out["interval"] = fingerprint.get("interval")
        tickers = fingerprint.get("tickers")
        out["tickers"] = len(tickers) if isinstance(tickers, Mapping) else None
    for key in _CODE_KEYS:
        if manifest.get(key) is not None:
            out[key] = manifest[key]
    libraries = manifest.get("libraries")
    if isinstance(libraries, Mapping) and libraries.get("uv.lock"):
        out["uv_lock"] = libraries["uv.lock"]
    return out or None
