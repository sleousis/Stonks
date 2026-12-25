"""Code strategies (Strategy Studio): where they live and how they load.

A code strategy's source is written content-addressed to the user
strategies directory and is never imported into the server. Loading one
starts a sandbox worker (:mod:`stonks.sandbox`) and returns a proxy class
built from what the worker reports (REQ-STRAT-CODE-7).

A registered code strategy's class path lives under the
``stonks_user_strategies`` namespace, backed by those files; the directory
is deliberately *not* on ``sys.path``. :class:`UserStrategyFinder` is a
``sys.meta_path`` finder that resolves exactly that namespace, and only
while Python strategies are on (``stonks.sandbox.boundary``: the switch
``[api] allow_code_strategies``, and only on Linux; ``Services.start`` installs it
with a check that reads the setting, console override included, on every
import, and ``Services.shutdown`` removes it):

- ``stonks_user_strategies`` itself is an empty package;
- ``stonks_user_strategies.<stem>`` is ``<user_strategies_dir>/<stem>.py``,
  where ``<stem>`` must be ``[a-z0-9_]{1,80}`` and the file must already
  exist in that directory (the Studio wrote it, after its smoke check,
  when the strategy was registered). Its module holds the sandboxed proxy
  class, never the user's code.

Nothing is loaded eagerly: the hook only acts when something imports a
module of that namespace.
"""

from __future__ import annotations

import contextlib
import importlib.abc
import importlib.machinery
import re
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

from stonks.logging import get_logger
from stonks.sandbox import CodeSandbox, make_sandbox
from stonks.sandbox.strategy import SandboxedStrategy, sandboxed_strategy_class

if TYPE_CHECKING:  # pragma: no cover
    from stonks.config import Settings

USER_NAMESPACE = "stonks_user_strategies"
_STEM = re.compile(r"^[a-z0-9_]{1,80}$")

_log = get_logger("stonks.app.user_strategies")
_load_lock = threading.Lock()


def user_strategies_dir(settings: Settings) -> Path:
    """Where code drafts are written: ``user_strategies`` next to the
    registry's artifacts directory (``data/user_strategies`` by default)."""
    return Path(settings.registry.artifacts_dir).parent / "user_strategies"


def code_sandbox(settings: Settings) -> CodeSandbox:
    """The sandbox code strategies run in. The worker may never read the
    lake, the state, the artifacts or the user strategies directory."""
    deny = [
        Path(settings.lake.path).parent,
        Path(settings.state.path).parent,
        Path(settings.registry.artifacts_dir),
        user_strategies_dir(settings),
    ]
    return make_sandbox(settings.sandbox, deny_roots=deny)


def load_user_strategy(
    module_name: str, file: Path, sandbox: CodeSandbox, *, fit_timeout: float = 600.0
) -> type[SandboxedStrategy]:
    """The sandboxed proxy class of ``file``, registered as ``module_name``
    in ``sys.modules`` (so its ``module:Class`` path resolves). Loaded once
    per process; raises :class:`~stonks.sandbox.SandboxCallError` when the
    module does not load in the sandbox."""
    with _load_lock:
        module = sys.modules.get(module_name)
        cls = getattr(module, "__sandboxed_class__", None) if module is not None else None
        if isinstance(cls, type) and issubclass(cls, SandboxedStrategy):
            return cls
        cls = sandboxed_strategy_class(sandbox, file, module_name, fit_timeout=fit_timeout)
        module = ModuleType(module_name)
        module.__file__ = str(file)
        module.__sandboxed_class__ = cls  # type: ignore[attr-defined]
        setattr(module, cls.__name__, cls)
        sys.modules[module_name] = module
        _log.info("user_strategy.loaded", module=module_name, cls=cls.__name__)
        return cls


class _EmptyPackageLoader(importlib.abc.Loader):
    def create_module(self, spec: importlib.machinery.ModuleSpec) -> ModuleType | None:
        return None

    def exec_module(self, module: ModuleType) -> None:
        return None


class _SandboxedLoader(importlib.abc.Loader):
    """Fills the module with the sandboxed proxy class; never executes the
    file in this process."""

    def __init__(self, file: Path, sandbox: CodeSandbox, fit_timeout: float) -> None:
        self._file = file
        self._sandbox = sandbox
        self._fit_timeout = fit_timeout

    def create_module(self, spec: importlib.machinery.ModuleSpec) -> ModuleType | None:
        return None

    def exec_module(self, module: ModuleType) -> None:
        cls = sandboxed_strategy_class(
            self._sandbox, self._file, module.__name__, fit_timeout=self._fit_timeout
        )
        module.__file__ = str(self._file)
        module.__sandboxed_class__ = cls  # type: ignore[attr-defined]
        setattr(module, cls.__name__, cls)


class UserStrategyFinder(importlib.abc.MetaPathFinder):
    def __init__(
        self,
        directory: Path,
        sandbox: CodeSandbox,
        *,
        fit_timeout: float = 600.0,
        enabled: Callable[[], bool] | None = None,
    ) -> None:
        self._dir = Path(directory).resolve()
        self._sandbox = sandbox
        self._fit_timeout = fit_timeout
        self._enabled = enabled

    def _open(self) -> bool:
        if self._enabled is None:
            return True
        try:
            return bool(self._enabled())
        except Exception:  # an unreadable switch keeps code closed
            _log.warning("user_strategy.switch_unreadable", exc_info=True)
            return False

    def find_spec(
        self, fullname: str, path: Sequence[str] | None, target: Any = None
    ) -> importlib.machinery.ModuleSpec | None:
        if fullname.partition(".")[0] != USER_NAMESPACE or not self._open():
            return None
        if fullname == USER_NAMESPACE:
            spec = importlib.machinery.ModuleSpec(fullname, _EmptyPackageLoader(), is_package=True)
            spec.submodule_search_locations = []
            return spec
        prefix, _, stem = fullname.partition(".")
        if prefix != USER_NAMESPACE or not _STEM.match(stem):
            return None
        file = (self._dir / f"{stem}.py").resolve()
        if file.parent != self._dir or not file.is_file():
            return None
        _log.info("user_strategy.import", module=fullname)
        loader = _SandboxedLoader(file, self._sandbox, self._fit_timeout)
        return importlib.machinery.ModuleSpec(fullname, loader, origin=str(file))


def install(
    directory: Path,
    sandbox: CodeSandbox,
    *,
    fit_timeout: float = 600.0,
    enabled: Callable[[], bool] | None = None,
) -> UserStrategyFinder:
    finder = UserStrategyFinder(directory, sandbox, fit_timeout=fit_timeout, enabled=enabled)
    sys.meta_path.append(finder)
    return finder


def install_for(
    settings: Settings, *, enabled: Callable[[], bool] | None = None
) -> UserStrategyFinder:
    """:func:`install` for the user strategies directory of ``settings``.
    ``enabled`` is asked on every import (``None``: always open)."""
    return install(
        user_strategies_dir(settings),
        code_sandbox(settings),
        fit_timeout=settings.sandbox.fit_timeout_seconds,
        enabled=enabled,
    )


def uninstall(finder: UserStrategyFinder) -> None:
    with contextlib.suppress(ValueError):
        sys.meta_path.remove(finder)


__all__ = [
    "USER_NAMESPACE",
    "UserStrategyFinder",
    "code_sandbox",
    "install",
    "install_for",
    "load_user_strategy",
    "uninstall",
    "user_strategies_dir",
]
