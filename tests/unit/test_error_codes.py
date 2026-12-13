"""The error code registry lists every problem ``code`` the API can answer
(REQ-API-ERR-6), and the docs and console read it (REQ-API-DOCS-9)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from stonks.app.error_codes import ERROR_CODES, ErrorCode, catalog, is_refusal, lookup

SRC = Path(__file__).resolve().parents[2] / "src" / "stonks"

#: Errors outside the AppError tree whose code the API passes on unchanged
#: (assistant skills, attachments, PDFs and model switches).
_PASSED_THROUGH = {"SkillError", "AttachmentError", "PdfError", "SwitchRefused"}


def _name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _literal(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


class _ClassInfo:
    def __init__(self, node: ast.ClassDef) -> None:
        self.bases = [b for b in (_name(x) for x in node.bases) if b]
        self.code: str | None = None
        self.code_index: int | None = None  # positional index of ``code`` in __init__
        self.code_default: str | None = None
        for stmt in node.body:
            target, value = None, None
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                target, value = _name(stmt.targets[0]), stmt.value
            elif isinstance(stmt, ast.AnnAssign):
                target, value = _name(stmt.target), stmt.value
            if target == "code" and _literal(value):
                self.code = _literal(value)
            if isinstance(stmt, ast.FunctionDef) and stmt.name == "__init__":
                args = stmt.args
                positional = [a.arg for a in args.args][1:]
                if "code" in positional:
                    self.code_index = positional.index("code")
                    defaults = args.defaults
                    offset = len(args.args) - len(defaults)
                    for i, d in enumerate(defaults):
                        if args.args[offset + i].arg == "code":
                            self.code_default = _literal(d)
                for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True):
                    if a.arg == "code":
                        self.code_index = -1
                        self.code_default = _literal(d)


def _scan() -> dict[str, list[str]]:
    """Every code the source raises: ``code -> [where]``."""
    classes: dict[str, _ClassInfo] = {}
    calls: list[tuple[ast.Call, str]] = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        where = path.relative_to(SRC).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                classes[node.name] = _ClassInfo(node)
            elif isinstance(node, ast.Call):
                calls.append((node, f"{where}:{node.lineno}"))
    errors = {"AppError", *_PASSED_THROUGH}
    grew = True
    while grew:
        grew = False
        for name, info in classes.items():
            if name not in errors and any(b in errors for b in info.bases):
                errors.add(name)
                grew = True

    def code_index(name: str) -> int | None:
        seen: set[str] = set()
        while name in classes and name not in seen:
            seen.add(name)
            info = classes[name]
            if info.code_index is not None:
                return info.code_index
            parents = [b for b in info.bases if b in classes]
            if not parents:
                return None
            name = parents[0]
        return None

    found: dict[str, list[str]] = {}
    for name in errors & classes.keys():
        info = classes[name]
        for code in (info.code, info.code_default):
            if code:
                found.setdefault(code, []).append(f"class {name}")
    for call, where in calls:
        fn = _name(call.func)
        code = None
        if fn in errors:
            code = next((_literal(k.value) for k in call.keywords if k.arg == "code"), None)
            index = code_index(fn)
            if code is None and index is not None and 0 <= index < len(call.args):
                code = _literal(call.args[index])
        elif fn == "problem":
            code = next((_literal(k.value) for k in call.keywords if k.arg == "code"), None)
        elif fn == "_problem" and len(call.args) > 1:
            code = _literal(call.args[1])
        if code:
            found.setdefault(code, []).append(where)
    return found


def test_every_code_the_source_raises_is_listed() -> None:
    missing = {code: where for code, where in _scan().items() if code not in ERROR_CODES}
    assert not missing, f"add these codes to stonks.app.error_codes: {missing}"


def test_the_scan_finds_the_known_codes() -> None:
    # A guard on the scanner itself: class codes, instance codes and
    # middleware codes are all seen.
    found = _scan()
    for code in ("step_up_required", "link_used", "price_moved", "idempotency_key_reused"):
        assert code in found


def test_status_fallback_codes_are_listed() -> None:
    from stonks.app.error_codes import CODE_BY_STATUS, GENERIC_CODES

    assert set(CODE_BY_STATUS.values()) <= ERROR_CODES.keys()
    assert ERROR_CODES.keys() >= GENERIC_CODES


def test_every_entry_is_plain_and_complete() -> None:
    for entry in ERROR_CODES.values():
        assert re.fullmatch(r"[a-z_]+", entry.code)
        assert 400 <= entry.status <= 599
        for text in (entry.meaning, entry.action):
            assert text.endswith("."), entry.code
            assert ";" not in text and "—" not in text, entry.code


def test_codes_are_sorted_and_exported() -> None:
    assert list(ERROR_CODES) == sorted(ERROR_CODES)
    rows = catalog()
    assert [r["code"] for r in rows] == list(ERROR_CODES)
    assert set(rows[0]) == {"code", "status", "meaning", "action", "refusal", "generic"}
    generic = {r["code"] for r in rows if r["generic"]}
    assert {"not_found", "conflict", "error"} <= generic
    assert "step_up_required" not in generic


def test_lookup_and_refusal() -> None:
    assert lookup("step_up_required") == ERROR_CODES["step_up_required"]
    assert lookup("nope") is None
    assert lookup(None) is None
    assert is_refusal("forbidden")
    assert is_refusal("order_refused")
    assert not is_refusal("not_found")
    assert not is_refusal(None)


def test_a_duplicate_code_is_refused() -> None:
    from stonks.app.error_codes import _codes

    entry = ErrorCode("x", 400, "A.", "B.")
    with pytest.raises(ValueError, match="twice"):
        _codes(entry, entry)
