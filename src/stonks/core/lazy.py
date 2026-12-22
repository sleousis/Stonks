"""Package exports that load on first use (PEP 562).

A package ``__init__`` that re-exports from a module that needs numpy,
pandas or a vendor SDK makes every import of the package pay for it, even
one that only wants a settings model. ``lazy_exports`` builds the
package's ``__getattr__`` so those names load when first read
(performance plan row 4). List the same names under ``TYPE_CHECKING`` so
type checkers still see them.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable, Mapping
from typing import Any


def lazy_exports(package: str, names: Mapping[str, str]) -> Callable[[str], Any]:
    """``__getattr__`` for ``package`` that imports ``names[attr]`` (a module
    path) on first use and caches the value on the package."""
    table = dict(names)

    def __getattr__(attr: str) -> Any:
        module = table.get(attr)
        if module is None:
            raise AttributeError(f"module {package!r} has no attribute {attr!r}")
        value = getattr(importlib.import_module(module), attr)
        owner = sys.modules.get(package)
        if owner is not None:
            owner.__dict__[attr] = value
        return value

    return __getattr__
