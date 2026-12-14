"""Compare our MCP protocol revision with the published one (REQ-API-MCP-16).

``stonks.mcp.protocol.PROTOCOL_REVISION`` is the newest revision the server
offers. ``tests/unit/test_mcp_protocol.py`` ties it to the installed ``mcp``
SDK. This check, part of every release, ties it to the specification, whose
"latest" page leads to the dated one. It also checks that the locked SDK is inside the pin of ``pyproject.toml``.

    uv run python -m tools.mcp_revision_check

Exit 1 means a newer revision is out (upgrade ``mcp``, then set
``PROTOCOL_REVISION``) or that the specification could not be read. Standard
library only, so the release workflow runs it without an install.
"""

from __future__ import annotations

import re
import tomllib
import urllib.request
from collections.abc import Callable
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPEC_URL = "https://modelcontextprotocol.io/specification/latest"
_DATED = re.compile(r"/specification/(\d{4}-\d{2}-\d{2})(?:/|$)")


def supported_revision(root: Path) -> str:
    text = (root / "src" / "stonks" / "mcp" / "protocol.py").read_text(encoding="utf-8")
    found = re.search(r'^PROTOCOL_REVISION = "(\d{4}-\d{2}-\d{2})"$', text, re.M)
    if found is None:
        raise ValueError("stonks/mcp/protocol.py has no dated PROTOCOL_REVISION")
    return found[1]


def sdk_versions(root: Path) -> tuple[str, str]:
    """``(lowest allowed, locked)`` version of the ``mcp`` SDK."""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    pins = [re.match(r"mcp>=([\d.]+)", d) for d in project["project"]["dependencies"]]
    low = next((m[1] for m in pins if m is not None), None)
    locked = next((p["version"] for p in lock["package"] if p["name"] == "mcp"), None)
    if low is None or locked is None:
        raise ValueError("pyproject.toml needs an mcp>=X.Y.Z pin and uv.lock a locked mcp")
    return low, locked


def _release(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version)[:3])


def revision_in(url: str) -> str:
    """The revision in the address the specification's latest page leads to."""
    found = _DATED.search(url)
    if found is None:
        raise ValueError("the specification's latest page names no dated revision")
    return found[1]


def published_revision() -> str:
    request = urllib.request.Request(SPEC_URL, headers={"User-Agent": "release-check"})
    with urllib.request.urlopen(request, timeout=30) as resp:
        return revision_in(resp.geturl())


def check(root: Path, published: Callable[[], str]) -> list[str]:
    """What is wrong, one sentence each."""
    problems: list[str] = []
    ours = supported_revision(root)
    low, locked = sdk_versions(root)
    if _release(locked) < _release(low):
        problems.append(f"uv.lock holds mcp {locked}, under the pin mcp>={low}")
    try:
        current = published()
    except (OSError, ValueError) as exc:
        return [*problems, f"could not read the published MCP revision ({type(exc).__name__})"]
    if current > ours:
        problems.append(
            f"MCP revision {current} is out and Stonks offers {ours}: upgrade the mcp SDK "
            f"(locked {locked}), then set PROTOCOL_REVISION"
        )
    elif current < ours:
        problems.append(f"Stonks offers MCP revision {ours}, but the newest published is {current}")
    return problems


def main() -> int:
    problems = check(REPO, published_revision)
    for problem in problems:
        print(f"::warning::{problem}")
    if not problems:
        print(f"MCP revision {supported_revision(REPO)} is current")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
