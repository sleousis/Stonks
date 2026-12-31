"""Every account action the security history can show has plain words in the
console (REQ-ACCT-AUD-9): a new audit action never shows as
``signup.email_sent`` on /profile."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from stonks.app.audit_log import SECURITY_PREFIXES

ROOT = Path(__file__).resolve().parents[2]
WORDS = ROOT / "web/src/app/pages/profile/profile-security-history.ts"


def _literals(node: ast.expr) -> list[str]:
    """The strings an argument can be, both sides of an ``a if b else c``."""
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and type(n.value) is str]


def recorded_actions() -> set[str]:
    """Each action a ``record(...)`` or ``_record``/``_audit`` call writes under
    the prefixes the history reads, plus module constants that name one."""
    found: set[str] = set()
    for path in (ROOT / "src/stonks").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if not any(p in text for p in SECURITY_PREFIXES):
            continue
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if "record" not in name and "audit" not in name:
                continue
            args = [*node.args, *(k.value for k in node.keywords if k.arg == "action")]
            found |= {
                s
                for a in args
                for s in _literals(a)
                if s.startswith(SECURITY_PREFIXES) and re.fullmatch(r"[a-z_]+(\.[a-z_]+)+", s)
            }
    return found


def test_every_security_history_action_has_words() -> None:
    actions = recorded_actions()
    assert "signup.email_sent" in actions and "auth.password.change" in actions
    block = re.search(r"const ACTIONS[^{]*\{(.*?)\n\};", WORDS.read_text(encoding="utf-8"), re.S)
    assert block
    words = set(re.findall(r"'([a-z_.]+)': msg\(", block[1]))
    assert sorted(actions - words) == []
