"""stonks-monitor stays small and safe to run beside the app: it imports no
app library, opens no window and changes nothing."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

from stonks.platform_monitor import hidden

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "stonks" / "platform_monitor"

#: What the monitor's own venv holds (deploy/monitor/windows/requirements.txt)
#: plus the standard library.
ALLOWED_THIRD_PARTY = {"psutil", "pydantic", "pydantic_core", "annotated_types", "typing_extensions",
                       "typing_inspection", "pynvml"}  # fmt: skip


def test_the_monitor_imports_no_app_or_heavy_library():
    code = (
        "import sys, json\n"
        "import stonks.platform_monitor.__main__\n"
        "import stonks.platform_monitor.server, stonks.platform_monitor.bridge\n"
        "from stonks.platform_monitor.sources import discover_sources\n"
        "discover_sources()\n"
        "print(json.dumps(sorted(sys.modules)))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True
    )
    modules = json.loads(done.stdout)
    stonks = {m for m in modules if m == "stonks" or m.startswith("stonks.")}
    assert all(m == "stonks" or m.startswith("stonks.platform_monitor") for m in stonks), stonks
    for heavy in (
        "pandas",
        "numpy",
        "duckdb",
        "fastapi",
        "uvicorn",
        "structlog",
        "httpx",
        "requests",
    ):
        assert heavy not in modules, heavy


def test_requirements_match_the_allowed_imports():
    req = PACKAGE.parents[2] / "deploy" / "monitor" / "windows" / "requirements.txt"
    names = {
        line.split("==")[0].strip().replace("-", "_").lower()
        for line in req.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }
    names = {"pynvml" if n == "nvidia_ml_py" else n for n in names}
    assert names == ALLOWED_THIRD_PARTY


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
    return found


def test_only_hidden_py_starts_child_processes():
    for path in PACKAGE.rglob("*.py"):
        uses = _imports(path) & {"subprocess", "os"}
        if path.name == "hidden.py":
            continue
        assert "subprocess" not in uses, path
        text = path.read_text(encoding="utf-8")
        for call in ("os.system", "os.popen", "os.startfile", "os.spawn", "Popen("):
            assert call not in text, (path, call)


def test_every_third_party_import_is_allowed():
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    for path in PACKAGE.rglob("*.py"):
        for name in _imports(path) - stdlib - {"stonks"}:
            assert name in ALLOWED_THIRD_PARTY, (path, name)


def test_child_processes_get_create_no_window_on_windows(monkeypatch):
    assert hidden.hidden_flags("win32") == 0x08000000
    assert hidden.hidden_flags("linux") == 0
    seen = {}

    def fake_run(args, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(hidden.subprocess, "run", fake_run)
    monkeypatch.setattr(
        hidden, "hidden_flags", lambda platform=sys.platform: hidden.CREATE_NO_WINDOW
    )
    hidden.run_hidden(["nvidia-smi"], timeout=5)
    assert seen["creationflags"] == hidden.CREATE_NO_WINDOW
    assert seen["stdin"] == subprocess.DEVNULL
    assert seen["timeout"] == 5


def test_no_route_handler_writes_or_restarts_anything():
    """Read only: the servers define GET handlers and refuse the rest."""
    for name in ("server.py", "bridge.py"):
        text = (PACKAGE / name).read_text(encoding="utf-8")
        assert "do_POST = do_PUT = do_PATCH = do_DELETE = _refuse" in text
        for word in ("restart", "/stop", "/start", "/kill"):
            assert f'"{word}' not in text
