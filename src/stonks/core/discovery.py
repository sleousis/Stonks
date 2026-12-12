"""Plugin discovery: the one helper every registry uses to find its plugins.

A registry in Stonks is a package whose public modules each add one
plugin, so a new plugin is one new module and no list is edited. This
module holds the shared steps, so every registry skips the same modules,
filters classes the same way and reports a duplicate the same way.

- :func:`public_module_names` and :func:`public_modules` list and import
  the public submodules of a package (names starting with ``_`` and the
  names in ``skip`` are left out).
- :func:`import_once` imports them once per process, thread safe, for
  registries filled by a decorator such as ``@register_rule``.
- :func:`discover_classes` scans the modules for concrete subclasses of a
  base and keys them by an attribute. :func:`discover_instances` builds one
  instance of each.
- :func:`register_into` is the duplicate rule for decorator registries.

Standard library only, so :mod:`stonks.core` stays dependency free.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import threading
from collections.abc import Callable, Collection, MutableMapping
from types import ModuleType
from typing import Any, cast

__all__ = [
    "DuplicatePluginError",
    "discover_classes",
    "discover_instances",
    "import_once",
    "public_module_names",
    "public_modules",
    "register_into",
]

#: The default modules a registry skips: the one that defines its base.
DEFAULT_SKIP: tuple[str, ...] = ("base",)


class DuplicatePluginError(ValueError, RuntimeError):
    """Two different plugins claim the same key. It is both a
    ``ValueError`` and a ``RuntimeError``, so callers that caught either
    before the registries shared this helper still catch it."""


def _package(package: ModuleType | str) -> ModuleType:
    return importlib.import_module(package) if isinstance(package, str) else package


def public_module_names(
    package: ModuleType | str,
    *,
    skip: Collection[str] = DEFAULT_SKIP,
    prefix: str = "",
) -> list[str]:
    """The short names of ``package``'s public submodules, in pkgutil
    order, without importing them. A name is public when it does not start
    with ``_``, is not in ``skip`` and starts with ``prefix``."""
    pkg = _package(package)
    return [
        info.name
        for info in pkgutil.iter_modules(pkg.__path__)
        if not info.name.startswith("_") and info.name not in skip and info.name.startswith(prefix)
    ]


def public_modules(
    package: ModuleType | str,
    *,
    skip: Collection[str] = DEFAULT_SKIP,
    prefix: str = "",
) -> list[ModuleType]:
    """Import and return ``package``'s public submodules, in pkgutil order
    (see :func:`public_module_names`)."""
    pkg = _package(package)
    return [
        importlib.import_module(f"{pkg.__name__}.{name}")
        for name in public_module_names(pkg, skip=skip, prefix=prefix)
    ]


_ImportKey = tuple[str, frozenset[str], str]

_meta_lock = threading.Lock()
_locks: dict[_ImportKey, threading.RLock] = {}
_done: set[_ImportKey] = set()
_active: set[_ImportKey] = set()


def import_once(
    package: ModuleType | str,
    *,
    skip: Collection[str] = DEFAULT_SKIP,
    prefix: str = "",
) -> None:
    """Import ``package``'s public submodules once per process, so the
    decorators in them fill their registry. Thread safe: a second thread
    waits for the first to finish. A module that fails to import raises,
    and the next call tries again. A call made while the same discovery
    is running on this thread (a plugin module that reads its registry at
    import) returns at once."""
    name = package if isinstance(package, str) else package.__name__
    key: _ImportKey = (name, frozenset(skip), prefix)
    if key in _done:
        return
    with _meta_lock:
        lock = _locks.setdefault(key, threading.RLock())
    with lock:
        if key in _done or key in _active:
            return
        _active.add(key)
        try:
            public_modules(package, skip=skip, prefix=prefix)
            _done.add(key)
        finally:
            _active.discard(key)


def discover_classes[T](
    package: ModuleType | str,
    base: type[T],
    key: str,
    *,
    skip: Collection[str] = DEFAULT_SKIP,
    require_key: bool = True,
    accept: Callable[[type[T]], bool] | None = None,
    what: str | None = None,
) -> dict[str, type[T]]:
    """``key value -> class`` for every concrete subclass of ``base``
    defined in one of ``package``'s public modules.

    Modules come in pkgutil order and classes in name order within a
    module. A class counts when it is defined in that module (not
    imported), subclasses ``base``, is not abstract and passes ``accept``.
    With ``require_key=False`` a class whose ``key`` is ``None`` or empty
    is skipped. Two classes with the same key raise
    :class:`DuplicatePluginError` naming both and ``what`` (the key name
    when ``what`` is ``None``). Callers cache the result themselves."""
    found: dict[str, type[T]] = {}
    for module in public_modules(package, skip=skip):
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ != module.__name__ or not issubclass(cls, base):
                continue
            if inspect.isabstract(cls) or (accept is not None and not accept(cls)):
                continue
            ident: Any = getattr(cls, key) if require_key else getattr(cls, key, None)
            if not require_key and not ident:
                continue
            if ident in found:
                raise DuplicatePluginError(
                    f"{what or key} {ident!r} is used by both "
                    f"{_dotted(found[ident])} and {_dotted(cls)}"
                )
            found[ident] = cls
    return found


def discover_instances[T](
    package: ModuleType | str,
    base: type[T],
    key: str,
    *,
    skip: Collection[str] = DEFAULT_SKIP,
    require_key: bool = True,
    accept: Callable[[type[T]], bool] | None = None,
    what: str | None = None,
) -> dict[str, T]:
    """:func:`discover_classes`, with each class built once with no
    arguments, for registries that hold one instance per plugin."""
    found = discover_classes(
        package, base, key, skip=skip, require_key=require_key, accept=accept, what=what
    )
    # Abstract classes were filtered out above, so each class can be built.
    return {ident: cast(Any, cls)() for ident, cls in found.items()}


def _dotted(obj: Any) -> str:
    return f"{obj.__module__}.{obj.__qualname__}"


def _origin(value: Any) -> Any:
    """The class or function behind a registry value (an instance's class)."""
    return value if hasattr(value, "__qualname__") else cast(Any, type(value))


def register_into[V](
    target: MutableMapping[str, V],
    name: str,
    value: V,
    *,
    what: str,
) -> V:
    """Put ``value`` (a class, a function or an instance) into ``target``
    under ``name``. The same definition seen again, by module and qualified
    name (its module was imported twice), replaces the entry. A different
    one raises :class:`DuplicatePluginError`. Returns ``value``."""
    existing = target.get(name)
    if existing is not None:
        old, new = _origin(existing), _origin(value)
        if (old.__module__, old.__qualname__) != (new.__module__, new.__qualname__):
            raise DuplicatePluginError(
                f"{what} {name!r} is registered twice: it is already registered by "
                f"{_dotted(old)}, so {_dotted(new)} cannot use it"
            )
    target[name] = value
    return value
