"""The object store seam behind off-machine backups (REQ-OPS-BAK-13).

An :class:`ObjectStore` keeps whole files under string keys: upload,
download, list by prefix, delete. Each kind is one module in
``stonks.ops.offsite.stores`` decorated with :func:`register_store`, found
by import, so a new kind (SFTP, a WebDAV share) is one new module.

A store only moves bytes. Encryption happens before upload
(:mod:`stonks.security.file_crypto`), so a store never sees plaintext.
"""

from __future__ import annotations

import importlib
import pkgutil
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from stonks.ops.config import OffsiteConfig

__all__ = [
    "ObjectInfo",
    "ObjectStore",
    "ObjectStoreError",
    "open_store",
    "register_store",
    "store_names",
]


class ObjectStoreError(RuntimeError):
    """The store could not be reached, or refused an operation. Messages
    never hold credentials."""


@dataclass(frozen=True)
class ObjectInfo:
    key: str
    size: int
    modified: datetime | None = None


class ObjectStore(ABC):
    """Whole files under string keys."""

    #: The name it is registered under (``[backup.offsite] store``).
    store_name: str = ""

    @classmethod
    @abstractmethod
    def from_config(cls, config: OffsiteConfig, environ: Mapping[str, str]) -> ObjectStore:
        """Build from settings, secrets from ``environ`` only."""

    @abstractmethod
    def upload(self, key: str, source: Path) -> None:
        """Store ``source`` under ``key``. The object appears whole or not
        at all."""

    @abstractmethod
    def download(self, key: str, dest: Path) -> None: ...

    @abstractmethod
    def list(self, prefix: str) -> list[ObjectInfo]: ...

    @abstractmethod
    def delete(self, key: str) -> None: ...

    def describe(self) -> str:
        """Where it stores, for messages (never a secret)."""
        return self.store_name


_S = TypeVar("_S", bound=type[ObjectStore])
_STORES: dict[str, type[ObjectStore]] = {}
_discovered = False
_lock = threading.RLock()


def register_store(name: str) -> Callable[[_S], _S]:
    """Class decorator: register an object store kind under ``name``."""

    def decorate(cls: _S) -> _S:
        existing = _STORES.get(name)
        if existing is not None and existing is not cls:
            raise ValueError(f"store {name!r} is already registered by {existing.__qualname__}")
        cls.store_name = name
        _STORES[name] = cls
        return cls

    return decorate


def _discover() -> None:
    global _discovered
    with _lock:
        if _discovered:
            return
        import stonks.ops.offsite.stores as package

        for info in pkgutil.iter_modules(package.__path__):
            importlib.import_module(f"{package.__name__}.{info.name}")
        _discovered = True


def store_names() -> list[str]:
    _discover()
    return sorted(_STORES)


def open_store(config: OffsiteConfig, environ: Mapping[str, str]) -> ObjectStore:
    """The configured store. Raises :class:`ObjectStoreError` for an
    unknown kind or missing settings."""
    _discover()
    cls = _STORES.get(config.store)
    if cls is None:
        raise ObjectStoreError(
            f"unknown off-site store {config.store!r}; known: {', '.join(store_names())}"
        )
    return cls.from_config(config, environ)
