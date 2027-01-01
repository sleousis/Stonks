"""What the clients of the Stonks REST API share: where a token may be
sent, the request id both logs carry, and an error answer as text.

The clients are :mod:`stonks.mcp.client`, :mod:`stonks.mcp.remote.api`,
:mod:`stonks.lab.offload.api_client` and :mod:`stonks.scheduling.api_client`
(the scheduler and the command line). Each keeps its own routes, error
types and hints. The deployer imports nothing of the app, so
``autodeploy/app_client.py`` reads the same fields itself
(``tests/unit/test_api_http.py`` holds all of them to one answer).
"""

from __future__ import annotations

import ipaddress
import json
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

import httpx2

#: The longest ``detail``, and the longest single field error, in the text.
MAX_DETAIL = 300
MAX_ERRORS = 10


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def host_of(base_url: str) -> str:
    return urlsplit(base_url).hostname or ""


def token_may_go_to(base_url: str, trusted_hosts: Iterable[str] = ()) -> bool:
    """Whether a token may be sent to ``base_url``: over https, to this
    computer, or to a plain-http host the operator lists."""
    host = host_of(base_url).lower()
    trusted = {h.lower() for h in trusted_hosts}
    return urlsplit(base_url).scheme == "https" or is_loopback(host) or host in trusted


def has_credentials(base_url: str) -> bool:
    """Whether the URL itself carries a name or a password."""
    parts = urlsplit(base_url)
    return bool(parts.username or parts.password)


def redact(text: str, token: str | None) -> str:
    return text.replace(token, "***") if token else text


def problem_body(resp: httpx2.Response) -> dict[str, Any] | None:
    """The problem document of an error answer, or ``None`` for anything else."""
    try:
        body = resp.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def problem_code(resp: httpx2.Response) -> str | None:
    """The API's stable machine code (``forbidden``, ``lake_busy``, ...)."""
    code = (problem_body(resp) or {}).get("code")
    return code if isinstance(code, str) else None


def problem_text(resp: httpx2.Response) -> str:
    """An error answer in one line: the title, the status, the detail, and
    which fields were wrong and why. The caller redacts its token."""
    body = problem_body(resp)
    if body is None:
        return f"API error {resp.status_code} (non-JSON response)"
    text = f"{body.get('title') or 'API error'} ({resp.status_code})"
    detail = str(body.get("detail") or "")
    if detail:
        text += f": {detail[:MAX_DETAIL]}"
    errors = body.get("errors")
    if isinstance(errors, list):
        said = [_field_error(e, detail) for e in errors if isinstance(e, dict)]
        listed = [s for s in said if s]
        if listed:
            more = len(listed) - MAX_ERRORS
            tail = f"; and {more} more" if more > 0 else ""
            text += f" [{'; '.join(listed[:MAX_ERRORS])}{tail}]"
    return text


def _field_error(error: dict[str, Any], detail: str) -> str:
    """One entry of a problem's ``errors``: a bad request value (``loc`` and
    ``msg``), one field the service refused (``field`` and ``message``), or a
    problem in a strategy's blocks, whose fix may be edits to send back.
    Empty when it says nothing the ``detail`` does not."""
    if "fix" in error:
        fix = error["fix"]
        where = ".".join([*error.get("blocks", [])[:1], error.get("field", "")]).strip(".")
        text = f"{where}: {error['message']['en']} {fix['text']['en']}"
        return f"{text} Edits: {json.dumps(fix['edits'])}" if fix.get("edits") else text
    where = ".".join(str(p) for p in error.get("loc") or []) or str(error.get("field") or "")
    why = str(error.get("msg") or error.get("message") or "")
    if not why or why == detail:
        return ""
    return f"{where}: {why[:MAX_DETAIL]}" if where else why[:MAX_DETAIL]
