"""The shared plugin discovery helper (``stonks.core.discovery``)."""

from __future__ import annotations

import importlib
import sys
import textwrap
import threading
import uuid
from pathlib import Path

import pytest

from stonks.core.discovery import (
    DuplicatePluginError,
    discover_classes,
    discover_instances,
    import_once,
    public_module_names,
    public_modules,
    register_into,
)


@pytest.fixture
def make_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Build a throwaway package from ``{module name: source}`` on sys.path.
    ``PKG`` in a source is replaced by the package's name."""
    monkeypatch.syspath_prepend(str(tmp_path))
    made: list[str] = []

    def make(modules: dict[str, str]) -> str:
        name = f"plugpkg_{uuid.uuid4().hex[:10]}"
        root = tmp_path / name
        root.mkdir()
        (root / "__init__.py").write_text("", encoding="utf-8")
        for module, source in modules.items():
            text = textwrap.dedent(source).replace("PKG", name)
            (root / f"{module}.py").write_text(text, encoding="utf-8")
        importlib.invalidate_caches()
        made.append(name)
        return name

    yield make
    for name in made:
        for key in [k for k in sys.modules if k == name or k.startswith(f"{name}.")]:
            del sys.modules[key]


BASE = """
from abc import ABC, abstractmethod

class Plugin(ABC):
    id: str | None = None

    @abstractmethod
    def run(self) -> None: ...
"""


def _plugin(pkg: str, cls: str, ident: str | None) -> str:
    return f"""
from {pkg}.base import Plugin

class {cls}(Plugin):
    id = {ident!r}

    def run(self) -> None:
        pass
"""


def _base(pkg: str) -> type:
    return importlib.import_module(f"{pkg}.base").Plugin


def test_public_modules_skip_private_and_named(make_package) -> None:
    pkg = make_package({"base": "", "_helpers": "", "alpha": "", "beta": "", "settings": ""})
    assert public_module_names(pkg) == ["alpha", "beta", "settings"]
    assert public_module_names(pkg, skip=("base", "settings")) == ["alpha", "beta"]
    assert public_module_names(pkg, skip=()) == ["alpha", "base", "beta", "settings"]
    assert public_module_names(pkg, prefix="b", skip=()) == ["base", "beta"]
    modules = public_modules(importlib.import_module(pkg))
    assert [m.__name__ for m in modules] == [f"{pkg}.alpha", f"{pkg}.beta", f"{pkg}.settings"]
    assert f"{pkg}._helpers" not in sys.modules


def test_discover_classes_keeps_concrete_classes_defined_in_module(make_package) -> None:
    pkg = make_package(
        {
            "base": BASE,
            "one": _plugin("PKG", "One", "one"),
            # An abstract subclass, an imported plugin and a non-plugin.
            "two": """
                from abc import abstractmethod
                from PKG.base import Plugin
                from PKG.one import One

                class Half(Plugin):
                    id = "half"

                    @abstractmethod
                    def more(self) -> None: ...

                class Two(Plugin):
                    id = "two"

                    def run(self) -> None:
                        pass

                class NotAPlugin:
                    id = "nope"
            """,
        }
    )
    found = discover_classes(pkg, _base(pkg), "id")
    assert list(found) == ["one", "two"]
    assert found["one"].__module__ == f"{pkg}.one"
    assert discover_classes(pkg, _base(pkg), "id", accept=lambda c: c.__name__ != "Two") == {
        "one": found["one"]
    }


def _two_plugins(make_package, first: str | None, second: str | None) -> str:
    return make_package(
        {"base": BASE, "a": _plugin("PKG", "A", first), "b": _plugin("PKG", "B", second)}
    )


def test_require_key_false_skips_empty_ids(make_package) -> None:
    pkg = _two_plugins(make_package, None, "b")
    found = discover_classes(pkg, _base(pkg), "id", require_key=False)
    assert list(found) == ["b"]
    pkg = _two_plugins(make_package, "", "b")
    assert list(discover_classes(pkg, _base(pkg), "id", require_key=False)) == ["b"]


def test_require_key_true_raises_on_missing_attribute(make_package) -> None:
    pkg = _two_plugins(make_package, "a", "b")
    with pytest.raises(AttributeError):
        discover_classes(pkg, _base(pkg), "missing")


def test_duplicate_key_is_value_and_runtime_error(make_package) -> None:
    pkg = _two_plugins(make_package, "same", "same")
    with pytest.raises(DuplicatePluginError, match=r"widget 'same' is used by both .*A and .*B"):
        discover_classes(pkg, _base(pkg), "id", what="widget")
    with pytest.raises(ValueError, match="id 'same'"):
        discover_classes(pkg, _base(pkg), "id")
    with pytest.raises(RuntimeError):
        discover_classes(pkg, _base(pkg), "id")


def test_import_once_imports_each_module_once_under_threads(make_package) -> None:
    pkg = make_package(
        {
            "count": "imports = 0\n",
            "slow": """
                import time
                import PKG.count as c
                c.imports += 1
                time.sleep(0.05)
            """,
            "_private": "import PKG.count as c\nc.imports += 100\n",
        }
    )
    barrier = threading.Barrier(8)
    errors: list[BaseException] = []

    def run() -> None:
        try:
            barrier.wait()
            import_once(pkg)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert importlib.import_module(f"{pkg}.count").imports == 1
    # Done: removing the module and asking again does not import it again.
    del sys.modules[f"{pkg}.slow"]
    import_once(pkg)
    assert f"{pkg}.slow" not in sys.modules


def test_import_once_retries_after_a_failed_import(make_package) -> None:
    pkg = make_package({"broken": "raise RuntimeError('not yet')\n"})
    with pytest.raises(RuntimeError, match="not yet"):
        import_once(pkg)
    path = Path(importlib.import_module(pkg).__path__[0]) / "broken.py"
    path.write_text("ok = True\n", encoding="utf-8")
    importlib.invalidate_caches()
    import_once(pkg)
    assert sys.modules[f"{pkg}.broken"].ok is True


def test_import_once_reentrant_call_returns(make_package) -> None:
    pkg = make_package(
        {"inner": "from stonks.core.discovery import import_once\nimport_once('PKG')\nok = True\n"}
    )
    import_once(pkg)
    assert sys.modules[f"{pkg}.inner"].ok is True


class _First:
    pass


def test_register_into_replaces_same_definition_and_refuses_another() -> None:
    target: dict[str, type] = {}
    assert register_into(target, "x", _First, what="thing") is _First

    # The same module and qualname, as after a module is imported twice.
    again = type("_First", (), {"__module__": _First.__module__, "__qualname__": "_First"})
    register_into(target, "x", again, what="thing")
    assert target["x"] is again

    class Other:
        pass

    with pytest.raises(
        DuplicatePluginError,
        match=r"thing 'x' is registered twice: it is already registered by .*_First, so .*Other",
    ):
        register_into(target, "x", Other, what="thing")
    with pytest.raises(ValueError):
        register_into(target, "x", Other, what="thing")
    with pytest.raises(RuntimeError):
        register_into(target, "x", Other, what="thing")
    assert target["x"] is again


def test_register_into_compares_instances_by_class() -> None:
    target: dict[str, object] = {}
    register_into(target, "x", _First(), what="thing")
    register_into(target, "x", _First(), what="thing")

    class Other:
        pass

    with pytest.raises(DuplicatePluginError):
        register_into(target, "x", Other(), what="thing")


def test_discover_instances_builds_one_of_each(make_package) -> None:
    pkg = _two_plugins(make_package, "a", "b")
    found = discover_instances(pkg, _base(pkg), "id")
    assert list(found) == ["a", "b"]
    assert type(found["a"]).__name__ == "A"
