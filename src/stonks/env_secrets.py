"""Secrets from files and the environment a process starts with.

Every entry point calls :func:`load_env` first. It does three things:

1. loads one ``.env`` (values already set win): the file ``STONKS_ENV_FILE``
   names, else the one of the project this code runs from
   (:func:`project_root`). A ``.env`` in the working folder or in a folder
   above the project is never read, so a checkout inside another one cannot
   reach the other one's data;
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
import sys
import tempfile
from collections.abc import MutableMapping
from pathlib import Path

from stonks.config import ENV_ONLY_SECRETS

#: Names the settings file to load instead of the project's own ``.env``.
ENV_FILE_VAR = "STONKS_ENV_FILE"

_PACKAGE = Path(__file__).absolute().parent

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


def project_root() -> Path | None:
    """The folder whose ``.env`` belongs to this code.

    A source tree (``<root>/src/stonks``, also as an editable install) has
    the folder with its ``pyproject.toml``. An installed copy has the folder
    that holds its virtual environment (``/app`` in the image). Anything
    else has none."""
    root = _PACKAGE.parent.parent
    if _PACKAGE.parent.name == "src" and (root / "pyproject.toml").is_file():
        return root
    venv = next((p for p in _PACKAGE.parents if (p / "pyvenv.cfg").is_file()), None)
    return venv.parent if venv is not None else None


def env_file() -> Path | None:
    """The settings file this start loads, or None when there is none."""
    named = (os.environ.get(ENV_FILE_VAR) or "").strip()
    if named:
        path = Path(named).absolute()
        if not path.exists() or path.is_dir():
            raise SecretFileError(f"{ENV_FILE_VAR} names {path}, which is not a file")
        return path
    root = project_root()
    own = root / ".env" if root is not None else None
    return own if own is not None and own.exists() and not own.is_dir() else None


def ignored_env_file() -> Path | None:
    """The nearest ``.env`` above the project. It is only named, never read."""
    base = project_root() or _PACKAGE
    return next((p / ".env" for p in base.parents if (p / ".env").is_file()), None)


_said: set[Path] = set()


def _say_ignored() -> None:
    """One line on stderr when a ``.env`` above the project is left alone and
    nothing names the data folder, so a start that counted on that file does
    not go on with an empty data folder unseen."""
    if (os.environ.get("STONKS_DATA_DIR") or "").strip():
        return
    ignored = ignored_env_file()
    if ignored is None or ignored in _said:
        return
    _said.add(ignored)
    sys.stderr.write(
        f"stonks: no .env of its own, and {ignored} belongs to another folder, so it is not "
        f"used. Set {ENV_FILE_VAR} to that path to use it, or STONKS_DATA_DIR for the data.\n"
    )


def load_env() -> None:
    """The start of every entry point: ``.env``, secret files, ``TMPDIR``."""
    path = env_file()
    if path is None:
        _say_ignored()
    else:
        try:
            from dotenv import load_dotenv
        except ImportError:  # pragma: no cover - a dependency, kept tolerant
            pass
        else:
            # always a path: without one python-dotenv searches every folder above
            load_dotenv(path, override=False)
    apply_secret_files()
    if ensure_tmpdir() is not None:
        tempfile.tempdir = None  # gettempdir() looks again
