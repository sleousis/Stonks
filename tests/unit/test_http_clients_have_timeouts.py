"""Never stall: every outbound HTTP client and call names a timeout
(REQ-OPS-XC-2, P49).

A static scan of ``src/stonks``. It fails on:

- an ``httpx`` or ``httpx2`` client (``Client``, ``AsyncClient``) or a module level
  ``httpx`` or ``requests`` call (``get``, ``post``, ``request``, ...)
  without ``timeout=``;
- ``urllib.request.urlopen`` and ``http.client`` connections without
  ``timeout=``;
- a ``websockets`` connect without ``open_timeout=``;
- a request on a ``requests`` session (``self._session.get(...)``) without
  ``timeout=``, since a session has no default timeout of its own.

A call that passes ``**kwargs`` is let through: the caller then owns the
timeout. A justified exception goes into ``ALLOWED`` with its reason.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "stonks"

#: The ``httpx`` package and its ``httpx2`` successor the app uses.
HTTPX = ("httpx", "httpx2")
VERBS = {"get", "post", "put", "patch", "delete", "head", "options", "request", "stream", "send"}
#: Fully qualified callables that must get a timeout keyword, and its name.
NEEDS: dict[str, tuple[str, ...]] = {
    **{f"{m}.{v}": ("timeout",) for m in HTTPX for v in VERBS - {"send"}},
    **{f"{m}.{c}": ("timeout",) for m in HTTPX for c in ("Client", "AsyncClient")},
    **{f"requests.{v}": ("timeout",) for v in VERBS - {"stream", "send"}},
    "urllib.request.urlopen": ("timeout",),
    "http.client.HTTPConnection": ("timeout",),
    "http.client.HTTPSConnection": ("timeout",),
    "websockets.connect": ("open_timeout",),
    "websockets.asyncio.client.connect": ("open_timeout",),
    "websockets.client.connect": ("open_timeout",),
    "websockets.sync.client.connect": ("open_timeout",),
}
#: ``path:line`` entries let through on purpose, each with its reason.
ALLOWED: dict[str, str] = {}


def _aliases(tree: ast.Module) -> dict[str, str]:
    """Local name -> fully qualified name, from the module's imports."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    names[a.asname] = a.name
                else:
                    names[a.name.split(".")[0]] = a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for a in node.names:
                names[a.asname or a.name] = f"{node.module}.{a.name}"
    return names


def _dotted(node: ast.expr) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _has(call: ast.Call, keys: tuple[str, ...]) -> bool:
    return any(k.arg is None or k.arg in keys for k in call.keywords)


def _resolve(name: str, aliases: dict[str, str]) -> str:
    head, _, rest = name.partition(".")
    full = aliases.get(head, head)
    return f"{full}.{rest}" if rest else full


def _session_call(call: ast.Call) -> bool:
    """A request on something named like a ``requests`` session."""
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr not in VERBS - {"stream", "send"}:
        return False
    target = _dotted(func.value) or ""
    return "session" in target.rsplit(".", 1)[-1].lower()


def violations(path: Path, root: Path = SRC) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    aliases = _aliases(tree)
    uses_requests = any(v.startswith("requests") for v in aliases.values())
    out: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _dotted(node.func)
        where = f"{path.relative_to(root.parent).as_posix()}:{node.lineno}"
        if name is not None:
            full = _resolve(name, aliases)
            keys = NEEDS.get(full)
            if keys is not None and not _has(node, keys):
                out.append(f"{where} {full}() without {keys[0]}=")
                continue
        if uses_requests and _session_call(node) and not _has(node, ("timeout",)):
            out.append(f"{where} session request without timeout=")
    return [v for v in out if v.split(" ", 1)[0] not in ALLOWED]


def test_every_outbound_http_client_and_call_has_a_timeout():
    found = [v for path in sorted(SRC.rglob("*.py")) for v in violations(path)]
    assert found == [], "HTTP clients or calls without a timeout:\n" + "\n".join(found)


def test_the_scan_catches_a_client_without_a_timeout(tmp_path):
    pkg = tmp_path / "src" / "stonks"
    pkg.mkdir(parents=True)
    bad = pkg / "bad.py"
    bad.write_text(
        "import httpx as h\n"
        "import requests\n"
        "from urllib.request import urlopen\n"
        "class C:\n"
        "    def __init__(self):\n"
        "        self._session = requests.Session()\n"
        "    def go(self, **kw):\n"
        "        h.Client()\n"
        "        h.AsyncClient(timeout=5)\n"
        "        requests.get('u')\n"
        "        urlopen('u')\n"
        "        self._session.get('u')\n"
        "        self._session.post('u', timeout=3)\n"
        "        self._session.get('u', **kw)\n",
        encoding="utf-8",
    )
    found = violations(bad, root=pkg)
    lines = sorted(int(v.split(":")[1].split(" ")[0]) for v in found)
    assert lines == [8, 10, 11, 12]
