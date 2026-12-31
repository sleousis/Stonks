"""Machine providers, one module each, found by name. None ships yet: the
terms and the account of a real one are the owner's to accept."""

from __future__ import annotations

import importlib
import inspect
import pkgutil

from stonks.lab.rented.provider import MachineProvider


def find_provider(name: str) -> MachineProvider | None:
    """The provider called ``name``, or ``None``."""
    for info in pkgutil.iter_modules(__path__):
        module = importlib.import_module(f"{__name__}.{info.name}")
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if (
                issubclass(cls, MachineProvider)
                and cls.__module__ == module.__name__
                and not inspect.isabstract(cls)
                and cls.name == name
            ):
                return cls()
    return None
