"""Render the REST reference (``docs/api/rest.md``) and the worked examples
(``stonks.api.examples``) from ``web/openapi.json``.

Regenerate after changing any route or model (after ``stonks.api.openapi``)::

    uv run python -m stonks.api.docs                     # rest.md and the example pages
    uv run python -m stonks.api.docs spec.json out.md    # custom paths, rest.md only

``tests/unit/test_api_docs.py`` and ``tests/unit/test_api_examples.py`` fail
when a checked-in file is stale.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from stonks.api.examples import SITE_URL, write_examples
from stonks.api.examples import slug as example_slug

DEFAULT_SPEC = Path("web/openapi.json")
DEFAULT_OUTPUT = Path("docs/api/rest.md")

_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
_REF_PREFIX = "#/components/schemas/"

_DIAGRAM = """\
```mermaid
flowchart LR
  C["Clients<br/>web UI, stonks mcp, scripts"] -->|"HTTP /api"| A["FastAPI app"]
  A --> S["Services"]
  S --> L[("lake.duckdb<br/>market data")]
  S --> T[("state.sqlite<br/>strategies, orders, ticks")]
```"""

_AUTH_NOTE = """\
Auth: every route except health and sign-in needs a credential: the browser
session cookie (plus `X-CSRF-Token` on writes) or `Authorization: Bearer stk_...`.
The Auth column names the permission a route checks (see `docs/security.md`).
"sign-in" means any signed-in user."""

_CONVENTIONS_NOTE = """\
## Conventions

Every route follows these rules. `tests/unit/test_api_conventions.py` and
`tests/unit/test_api_etag.py` check them.

- **List filters** (REQ-API-LIST-4). A filter is named after the field it
  matches (`ticker`, `status`, `strategy_id`). `since` and `until` pick records
  by when they happened, `start` and `end` the range of days a series covers
  (bars, charts, calendar days). All four are dates or times, and `start`
  comes with `end`. `sort` names a field from a fixed list and `dir` is `asc`
  or `desc`. `limit` (at least 1) and `offset` page through a list, and the
  answer gives `items`, `limit`, `offset` and `total`. Lists that grow
  while you read (orders, fills, audit log, jobs, lab runs) also give
  `next_cursor`: send it back as `cursor`.
- **Jobs** (REQ-API-JOBS-2). A route that starts background work answers
  `202 Accepted` with the job and a `Location` header to follow it
  (`/api/jobs/{id}`).
- **Unchanged reads** (REQ-API-MOB-3). A JSON read answers with an `ETag` and
  `Cache-Control: private, no-cache`. Send the tag back in `If-None-Match`
  and an unchanged answer is `304 Not Modified` with no body.
- **Safe changes to shared records** (REQ-API-WRITE-3). The read of a
  universe, watchlist, playbook, system setting or tax settings gives its
  `ETag`. Send it in `If-Match` with the change: when someone changed the
  record in between, the answer is `412` `precondition_failed` and nothing
  is written. Without `If-Match` the change goes through.
- **Open enums** (REQ-API-CONTRACT-9). A response enum (a job state, order
  status or mode) can gain a value in any release. Show a value you do not
  know as plain text. New values are listed under "New API values" in
  `CHANGELOG.md`."""


def _slug(name: str) -> str:
    """GitHub heading anchor."""
    return re.sub(r"[^a-z0-9 _-]", "", name.lower()).replace(" ", "-")


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _first_paragraph(text: str) -> str:
    return text.strip().split("\n\n", 1)[0] if text else ""


def _type(schema: dict[str, Any]) -> str:
    if "$ref" in schema:
        name = schema["$ref"].removeprefix(_REF_PREFIX)
        return f"[{name}](#{_slug(name)})"
    for key in ("anyOf", "oneOf"):
        if key in schema:
            return " \\| ".join(_type(s) for s in schema[key])
    if "allOf" in schema and len(schema["allOf"]) == 1:
        return _type(schema["allOf"][0])
    if "const" in schema:
        return json.dumps(schema["const"])
    if "enum" in schema:
        return " \\| ".join(json.dumps(v) for v in schema["enum"])
    kind = schema.get("type", "any")
    if isinstance(kind, list):
        return " \\| ".join(kind)
    if kind == "array":
        return f"list[{_type(schema.get('items', {}))}]"
    if kind == "object" and isinstance(schema.get("additionalProperties"), dict):
        return f"dict[str, {_type(schema['additionalProperties'])}]"
    if kind == "string" and "format" in schema:
        return schema["format"]
    return kind


def _body_type(content: dict[str, Any]) -> str:
    if not content:
        return ""
    if "application/json" in content:
        return _type(content["application/json"].get("schema", {}))
    media, body = sorted(content.items())[0]
    if media == "text/event-stream":
        data = body.get("itemSchema", {}).get("properties", {}).get("data", {})
        inner = data.get("contentSchema")
        return f"SSE of {_type(inner)}" if inner else "SSE"
    return f"`{media}`"


def auth_label(method: str, op: dict[str, Any], spec: dict[str, Any]) -> str:
    """What a route asks for: its permission, only a sign-in, or nothing."""
    permission = op.get("x-permission")
    if permission:
        return f"`{permission}`"
    return "sign-in" if op.get("security", spec.get("security")) else "none"


def _response_type(op: dict[str, Any]) -> str:
    for code in sorted(op.get("responses", {})):
        if code.startswith("2"):
            return _body_type(op["responses"][code].get("content", {}))
    return ""


def _operations(spec: dict[str, Any]) -> dict[str, list[tuple[str, str, dict[str, Any]]]]:
    by_tag: dict[str, list[tuple[str, str, dict[str, Any]]]] = {}
    for path in sorted(spec.get("paths", {})):
        item = spec["paths"][path]
        for method in _METHODS:
            if method in item:
                op = item[method]
                tag = (op.get("tags") or ["other"])[0]
                by_tag.setdefault(tag, []).append((method, path, op))
    return dict(sorted(by_tag.items()))


def _render_schema(name: str, schema: dict[str, Any]) -> list[str]:
    lines = [f"### {name}", ""]
    desc = _cell(_first_paragraph(schema.get("description", "")))
    if desc:
        lines += [desc, ""]
    props = schema.get("properties")
    if not props:
        return [*lines, f"Type: {_type(schema)}", ""]
    required = set(schema.get("required", []))
    lines += [
        "| Field | Type | Required | Description |",
        "|-------|------|----------|-------------|",
    ]
    for field, prop in props.items():
        req = "yes" if field in required else "no"
        prop_desc = _cell(_first_paragraph(prop.get("description", "")))
        lines.append(f"| `{field}` | {_type(prop)} | {req} | {prop_desc} |")
    return [*lines, ""]


_ERRORS_NOTE = """\
Every error answer is `application/problem+json` with a stable `code`.
Match on the code, not on `detail`, which is for people. The list comes from
`src/stonks/app/error_codes.py`. "Audited" marks a write refused on purpose:
it leaves a `request.refused` row in the audit log."""


def _render_error_codes(rows: list[dict[str, Any]]) -> list[str]:
    """The error catalog (REQ-API-DOCS-9) from OpenAPI ``x-error-codes``."""
    if not rows:
        return []
    out = [
        "## Error codes",
        "",
        _ERRORS_NOTE,
        "",
        "| Code | Status | Meaning | What to do |",
        "|------|--------|---------|------------|",
    ]
    for row in sorted(rows, key=lambda r: str(r.get("code", ""))):
        action = _cell(row.get("action", ""))
        if row.get("refusal"):
            action = f"{action} Audited."
        out.append(
            f"| `{row.get('code', '')}` | {row.get('status', '')} | "
            f"{_cell(row.get('meaning', ''))} | {action} |"
        )
    return [*out, ""]


def render_rest_markdown(spec: dict[str, Any]) -> str:
    info = spec.get("info", {})
    ops = _operations(spec)
    out = [
        "# REST API",
        "",
        "<!-- Generated by `uv run python -m stonks.api.docs` from web/openapi.json. "
        "Do not edit. -->",
        "",
        f"{info.get('title', 'API')} {info.get('version', '')}. {info.get('description', '')}",
        "",
        _DIAGRAM,
        "",
        _AUTH_NOTE,
        "",
        "Tags: " + " · ".join(f"[{tag}](#{_slug(tag)}-endpoints)" for tag in ops),
        "",
        _CONVENTIONS_NOTE,
        "",
    ]
    for tag, rows in ops.items():
        out += [
            f"## {tag} endpoints",
            "",
            f"[Example with curl]({SITE_URL}#{example_slug(tag)})",
            "",
            "| Method | Path | Summary | Auth | Request | Response |",
            "|--------|------|---------|------|---------|----------|",
        ]
        for method, path, op in rows:
            request = _body_type(op.get("requestBody", {}).get("content", {}))
            out.append(
                f"| {method.upper()} | `{path}` | {_cell(op.get('summary', ''))} | "
                f"{auth_label(method, op, spec)} | {request} | {_response_type(op)} |"
            )
        out.append("")
    out += _render_error_codes(spec.get("x-error-codes") or [])
    schemas = spec.get("components", {}).get("schemas", {})
    if schemas:
        out += ["## Schemas", ""]
        for name in sorted(schemas):
            out += _render_schema(name, schemas[name])
    return "\n".join(out).rstrip("\n") + "\n"


def write_rest(spec_path: Path = DEFAULT_SPEC, out: Path = DEFAULT_OUTPUT) -> Path:
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_rest_markdown(spec), encoding="utf-8", newline="\n")
    return out


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    spec = Path(args[0]) if args else DEFAULT_SPEC
    out = Path(args[1]) if len(args) > 1 else DEFAULT_OUTPUT
    print(f"wrote {write_rest(spec, out).as_posix()}")
    if not args:
        write_examples(json.loads(spec.read_text(encoding="utf-8")))
        print("wrote docs/api/examples and docs/site/examples.html")


if __name__ == "__main__":
    main()
