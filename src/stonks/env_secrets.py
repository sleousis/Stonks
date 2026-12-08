"""Secrets from files and the environment a process starts with.

Every entry point calls :func:`load_env` first. It does three things:

1. loads ``.env`` from the working folder (values already set win);
2. reads ``<NAME>_FILE`` for each secret in :data:`FILE_SECRETS` into
   ``<NAME>``, so a container gets its secrets as mounted files and no
   secret value sits in the container's environment, where ``docker
   inspect`` and the Docker API would show it;
3. creates the ``TMPDIR`` folder when it is set, so temporary files land
   there (a container's ``/tmp`` is memory and counts against its limit).

Standard library and python-dotenv only. Error messages name variables
and paths, never a secret value.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import MutableMapping
from pathlib import Path

from stonks.config import ENV_ONLY_SECRETS

#: Suffix of the variable that names a secret's file.
FILE_SUFFIX = "_FILE"

#: Secrets that may come from a file. ``STONKS_SECRET_KEY_FILE`` (a key file
#: read by :mod:`stonks.security.crypto`) predates this and still works.
FILE_SECRETS: tuple[str, ...] = (
    *ENV_ONLY_SECRETS,
    "STONKS_MCP_TOKEN",
    "STONKS_LAB_WORKER_TOKEN",
    "STONKS_NOTIFY_WEBHOOK_URL",
)


class SecretFileError(RuntimeError):
    """A ``<NAME>_FILE`` variable cannot be used. The message names the
    variable and the path, never the secret."""


def apply_secret_files(
    environ: MutableMapping[str, str] | None = None,
    names: tuple[str, ...] = FILE_SECRETS,
) -> list[str]:
    """Set ``NAME`` from the file ``NAME_FILE`` names, for each of ``names``.

    Surrounding white space (a trailing newline) is dropped. An empty plain
    value counts as unset. A plain value that differs from the file is an
    error, so nobody wonders which one is used. Returns the names set."""
    env = os.environ if environ is None else environ
    applied: list[str] = []
    for name in names:
        file_var = name + FILE_SUFFIX
        location = (env.get(file_var) or "").strip()
        if not location:
            continue
        try:
            value = Path(location).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise SecretFileError(
                f"{file_var} names {location}, which cannot be read ({type(exc).__name__})"
            ) from None
        if not value:
            raise SecretFileError(f"{file_var} names {location}, which is empty")
        current = env.get(name) or ""
        if current == value:
            continue
        if current:
            raise SecretFileError(f"set {name} or {file_var}, not both")
        env[name] = value
        applied.append(name)
    return applied


def ensure_tmpdir(environ: MutableMapping[str, str] | None = None) -> Path | None:
    """Create the ``TMPDIR`` folder when it is set and missing.

    Python ignores a ``TMPDIR`` that does not exist and falls back to
    ``/tmp``; creating it keeps temporary files where the deploy put them.
    Returns the folder, or None when ``TMPDIR`` is not set."""
    env = os.environ if environ is None else environ
    raw = (env.get("TMPDIR") or "").strip()
    if not raw:
        return None
    folder = Path(raw)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def load_env() -> None:
    """The start of every entry point: ``.env``, secret files, ``TMPDIR``."""
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - a dependency, kept tolerant
        pass
    else:
        load_dotenv(override=False)
    apply_secret_files()
    if ensure_tmpdir() is not None:
        tempfile.tempdir = None  # gettempdir() looks again
