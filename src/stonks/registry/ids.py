"""Safe names for anything that becomes a folder or a file of a bundle.

A strategy id is also the name of its folder under ``data/artifacts``, so it
is checked against one closed pattern before any file is written
(REQ-STRAT-SEC-4): letters, digits, ``_``, ``-`` and ``.``, starting with a
letter or a digit, no ``..`` and no dot at the end. Names Windows keeps for
devices (``nul``, ``con``) are refused too, so a bundle made on Linux can
move to Windows.
"""

from __future__ import annotations

import re

#: The longest accepted name. Windows allows about 260 characters for a whole
#: path, and a bundle holds files a few folders down.
MAX_NAME_CHARS = 100
#: How much of a class's own ``id`` a generated id keeps.
_MAX_STEM_CHARS = 48

_SAFE = re.compile(rf"[A-Za-z0-9][A-Za-z0-9_.\-]{{0,{MAX_NAME_CHARS - 1}}}")
_UNSAFE_RUN = re.compile(r"[^A-Za-z0-9_\-]+")
_DEVICES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)


class UnsafeStrategyId(ValueError):
    """A name that cannot be a folder or file of a bundle."""


def is_safe_name(name: str) -> bool:
    return (
        _SAFE.fullmatch(name) is not None
        and ".." not in name
        and not name.endswith(".")
        and name.split(".", 1)[0].lower() not in _DEVICES
    )


def check_name(name: str, *, what: str = "strategy id") -> str:
    """``name`` when it is safe, else :class:`UnsafeStrategyId`."""
    if not isinstance(name, str) or not is_safe_name(name):
        raise UnsafeStrategyId(
            f"{what} {str(name)[:80]!r} is not allowed: use letters, digits, '_', '-' and '.', "
            f"start with a letter or digit, and use at most {MAX_NAME_CHARS} characters"
        )
    return name


def generated_id(base: object, suffix: str) -> str:
    """``<base>_<suffix>`` with ``base`` (a class's own ``id``, which user
    code may set to anything) reduced to safe characters."""
    stem = _UNSAFE_RUN.sub("_", str(base or ""))[:_MAX_STEM_CHARS]
    return check_name(f"{stem.strip('_-') or 'strategy'}_{suffix}")
