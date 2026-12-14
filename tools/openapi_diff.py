"""Breaking change check of the REST contract against the last release (REQ-API-CONTRACT-5).

    uv run python -m tools.openapi_diff                 # against the newest v* tag
    uv run python -m tools.openapi_diff --base v1.0.0   # against a named tag or commit
    uv run python -m tools.openapi_diff --old a.json --new b.json

It compares ``web/openapi.json`` with the same file at the last release tag
and lists every breaking change:

- a path or method that is gone,
- a response field that is gone or has a new type,
- a new required input (a query, path or header parameter, or a request body
  field).

Adding paths, fields or optional inputs is not breaking. A breaking change is
allowed only when the ``[Unreleased]`` part of ``CHANGELOG.md`` has a
``### Breaking API changes`` heading with the owner's note under it. With no
release tag yet the check passes with a notice.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = "web/openapi.json"
CHANGELOG = REPO_ROOT / "CHANGELOG.md"
NOTE_HEADING = "### Breaking API changes"
_METHODS = {"get", "put", "post", "delete", "patch", "head", "options"}
_REF = "#/components/schemas/"
_JSON_KINDS = ("application/json", "multipart/form-data", "application/x-www-form-urlencoded")


@dataclass(frozen=True, order=True)
class Breaking:
    """One breaking change: where it is and what happened."""

    where: str
    what: str

    def __str__(self) -> str:
        return f"{self.where}: {self.what}"


def _resolve(spec: Mapping[str, Any], node: Any) -> tuple[str | None, Any]:
    """The schema a ``$ref`` names (with that name), or the node itself."""
    if isinstance(node, Mapping):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith(_REF):
            name = ref[len(_REF) :]
            return name, spec.get("components", {}).get("schemas", {}).get(name, {})
    return None, node


def _variants(spec: Mapping[str, Any], node: Any) -> list[Any]:
    """The alternatives of an ``anyOf`` or ``oneOf``, or the node alone."""
    _, node = _resolve(spec, node)
    if isinstance(node, Mapping):
        for key in ("anyOf", "oneOf"):
            if isinstance(node.get(key), list):
                return [_resolve(spec, v)[1] for v in node[key]]
    return [node]


def _kinds(spec: Mapping[str, Any], node: Any) -> frozenset[str]:
    """The JSON types a schema allows. ``null`` is left out: a field becoming
    nullable shows in the generated client's types, not here."""
    out: set[str] = set()
    for variant in _variants(spec, node):
        if not isinstance(variant, Mapping):
            continue
        kind = variant.get("type")
        if isinstance(kind, list):
            out.update(str(k) for k in kind)
        elif isinstance(kind, str):
            out.add(kind)
        elif "properties" in variant or "additionalProperties" in variant:
            out.add("object")
        elif "enum" in variant or "const" in variant:
            out.add("string")
    out.discard("null")
    # JSON has one number type and the generated client reads both as number.
    return frozenset("number" if k == "integer" else k for k in out)


def _object(spec: Mapping[str, Any], node: Any) -> Mapping[str, Any] | None:
    """The single object schema behind a node, unwrapping ``X | None``."""
    objects = [
        v
        for v in _variants(spec, node)
        if isinstance(v, Mapping) and isinstance(v.get("properties"), Mapping)
    ]
    return objects[0] if len(objects) == 1 else None


def _items(spec: Mapping[str, Any], node: Any) -> Any:
    arrays = [
        v for v in _variants(spec, node) if isinstance(v, Mapping) and v.get("type") == "array"
    ]
    return arrays[0].get("items") if len(arrays) == 1 else None


class _Walker:
    def __init__(self, old: Mapping[str, Any], new: Mapping[str, Any]) -> None:
        self.old = old
        self.new = new
        self.found: set[Breaking] = set()
        self._seen: set[tuple[str, int, int]] = set()

    def response(self, where: str, old: Any, new: Any) -> None:
        """Every field a client reads still comes back with its type."""
        key = ("out", id(_resolve(self.old, old)[1]), id(_resolve(self.new, new)[1]))
        if key in self._seen:
            return
        self._seen.add(key)
        name, _ = _resolve(self.old, old)
        label = name or where
        old_obj, new_obj = _object(self.old, old), _object(self.new, new)
        if old_obj is not None and new_obj is not None:
            new_props = new_obj["properties"]
            for prop, old_prop in old_obj["properties"].items():
                if prop not in new_props:
                    self.found.add(Breaking(label, f"response field `{prop}` removed"))
                    continue
                before, after = _kinds(self.old, old_prop), _kinds(self.new, new_props[prop])
                if before and after and before != after:
                    self.found.add(
                        Breaking(
                            label,
                            f"response field `{prop}` changed type "
                            f"{'|'.join(sorted(before))} -> {'|'.join(sorted(after))}",
                        )
                    )
                    continue
                self.response(f"{label}.{prop}", old_prop, new_props[prop])
            return
        old_items, new_items = _items(self.old, old), _items(self.new, new)
        if old_items is not None and new_items is not None:
            self.response(f"{label}[]", old_items, new_items)

    def request(self, where: str, old: Any, new: Any) -> None:
        """No input a client did not have to send is required now."""
        key = ("in", id(_resolve(self.old, old)[1]), id(_resolve(self.new, new)[1]))
        if key in self._seen:
            return
        self._seen.add(key)
        name, _ = _resolve(self.new, new)
        label = name or where
        old_obj, new_obj = _object(self.old, old), _object(self.new, new)
        if old_obj is None or new_obj is None:
            return
        was_required = set(old_obj.get("required", []))
        for prop in new_obj.get("required", []):
            if prop not in was_required:
                self.found.add(Breaking(label, f"request field `{prop}` is now required"))
        old_props = old_obj["properties"]
        for prop, new_prop in new_obj["properties"].items():
            if prop in old_props:
                self.request(f"{label}.{prop}", old_props[prop], new_prop)


def _operations(spec: Mapping[str, Any]) -> Iterator[tuple[str, str, Mapping[str, Any]]]:
    for path, item in spec.get("paths", {}).items():
        for method, op in item.items():
            if method in _METHODS and isinstance(op, Mapping):
                yield path, method, op


def _body(op: Mapping[str, Any]) -> Any:
    content = op.get("requestBody", {}).get("content", {})
    for kind in _JSON_KINDS:
        if kind in content:
            return content[kind].get("schema")
    return None


def _success(op: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for status, response in op.get("responses", {}).items():
        if str(status).startswith("2") and isinstance(response, Mapping):
            schema = response.get("content", {}).get("application/json", {}).get("schema")
            if schema:
                out[str(status)] = schema
    return out


def breaking_changes(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[Breaking]:
    """Every breaking change from the ``old`` contract to the ``new`` one."""
    walker = _Walker(old, new)
    new_ops = {(p, m): op for p, m, op in _operations(new)}
    for path, method, old_op in _operations(old):
        where = f"{method.upper()} {path}"
        new_op = new_ops.get((path, method))
        if new_op is None:
            walker.found.add(Breaking(where, "operation removed"))
            continue
        had = {(p.get("in"), p.get("name")) for p in old_op.get("parameters", [])}
        for param in new_op.get("parameters", []):
            if param.get("required") and (param.get("in"), param.get("name")) not in had:
                walker.found.add(
                    Breaking(where, f"new required {param.get('in')} parameter `{param['name']}`")
                )
        old_body, new_body = _body(old_op), _body(new_op)
        if new_body is not None and old_body is None and new_op["requestBody"].get("required"):
            walker.found.add(Breaking(where, "new required request body"))
        elif old_body is not None and new_body is not None:
            walker.request(where, old_body, new_body)
        new_success = _success(new_op)
        for status, schema in _success(old_op).items():
            if status in new_success:
                walker.response(f"{where} {status}", schema, new_success[status])
    return sorted(walker.found)


def owner_note(changelog: str) -> str | None:
    """The owner's note under ``### Breaking API changes`` in ``[Unreleased]``."""
    match = re.search(r"^## \[Unreleased\][^\n]*\n(.*?)(?=^## \[|\Z)", changelog, re.M | re.S)
    if not match:
        return None
    section = match.group(1)
    start = section.find(NOTE_HEADING)
    if start < 0:
        return None
    body = section[start + len(NOTE_HEADING) :]
    body = re.split(r"^### ", body, maxsplit=1, flags=re.M)[0].strip()
    return body or None


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False
        )
    except OSError:
        return None
    return done.stdout if done.returncode == 0 else None


def last_release_tag() -> str | None:
    """The newest ``vX.Y.Z`` tag, by version."""
    out = _git("tag", "--list", "v*", "--sort=-v:refname")
    tags = [t for t in (out or "").split() if re.fullmatch(r"v\d+\.\d+\.\d+", t)]
    return tags[0] if tags else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base", help="tag or commit to compare with (default: newest v* tag)")
    parser.add_argument("--old", type=Path, help="old contract file instead of a git ref")
    parser.add_argument("--new", type=Path, default=REPO_ROOT / SPEC_PATH)
    parser.add_argument("--changelog", type=Path, default=CHANGELOG)
    args = parser.parse_args(argv)

    if args.old is not None:
        old_text, base = args.old.read_text(encoding="utf-8"), str(args.old)
    else:
        base = args.base or last_release_tag()
        if base is None:
            print("openapi_diff: no release tag yet, nothing to compare with")
            return 0
        old_text = _git("show", f"{base}:{SPEC_PATH}")
        if old_text is None:
            print(f"openapi_diff: {SPEC_PATH} not found at {base}, nothing to compare with")
            return 0
    found = breaking_changes(json.loads(old_text), json.loads(args.new.read_text("utf-8")))
    if not found:
        print(f"openapi_diff: no breaking change against {base}")
        return 0
    print(f"openapi_diff: {len(found)} breaking change(s) against {base}:")
    for change in found:
        print(f"  - {change}")
    changelog = args.changelog.read_text("utf-8") if args.changelog.is_file() else ""
    if owner_note(changelog):
        print(f"Accepted: CHANGELOG.md [Unreleased] has a '{NOTE_HEADING}' note.")
        return 0
    print(
        f"Add a '{NOTE_HEADING}' heading with the owner's note to the [Unreleased] "
        "part of CHANGELOG.md, or keep the old shape."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
