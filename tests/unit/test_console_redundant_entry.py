"""The console never asks for the same thing twice in one flow (REQ-QUAL-A11Y-8, WCAG 3.3.7).

The inventory of flows with more than one step, and how each carries what
was typed:

- Sign-up, then "Use a different email": the form comes back with the email
  and name kept (``pages/signup/signup-state.ts``).
- Sign-up, then an expired confirm link: the new-link form starts from the
  email typed at sign-up in the same tab (``pages/signup/verify.page.ts``,
  spec ``verify.page.spec.ts``).
- Sign-in, then the second factor: the server keeps the first step, and the
  code step asks only for the code (``pages/login/login.page.ts``).
- Statement import, preview then commit: the commit sends the previewed file
  and mapping, nothing is picked again (``pages/connections/statement-import.page.ts``).
- Manual order, preview then place: one form serves both, so every field is
  kept between the preview and the order (``pages/orders/manual-ticket.page.ts``).

The one field that repeats an earlier entry is the new password's repeat on
the profile page. WCAG 3.3.7 allows it: it is there for security. Drag
actions and their single-press alternative are REQ-UX-A11Y-7
(``web/scripts/check-pointer.mjs``).
"""

from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web" / "src" / "app"
SOURCES = [
    p
    for p in WEB.rglob("*")
    if p.suffix in {".ts", ".html"}
    and not p.name.endswith(".spec.ts")
    and "generated" not in p.parts
]

#: A form field whose name says it repeats an earlier one.
_REPEAT_FIELD = re.compile(
    r"""(?:formControlName|name)\s*=\s*["'](?P<name>[\w-]*(?:repeat|retype|again|confirm_?(?:email|password))[\w-]*)["']""",
    re.I,
)
#: A group validator that makes two fields equal.
_SAME_AS = re.compile(r"sameAs\(\s*'(?P<a>\w+)'\s*,\s*'(?P<b>\w+)'\s*\)")

#: Repeats WCAG 3.3.7 allows, each with the exception it falls under.
ALLOWED = {
    ("pages/profile/profile.page.html", "repeat"): "security: a new password typed twice",
    ("pages/profile/profile.page.ts", "next=repeat"): "security: a new password typed twice",
}


def _found() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for p in SOURCES:
        text = p.read_text(encoding="utf-8")
        rel = p.relative_to(WEB).as_posix()
        for m in _REPEAT_FIELD.finditer(text):
            found.add((rel, m.group("name")))
        for m in _SAME_AS.finditer(text):
            found.add((rel, f"{m.group('a')}={m.group('b')}"))
    return found


def test_no_field_asks_again_for_what_was_typed_before():
    extra = sorted(_found() - set(ALLOWED))
    assert not extra, (
        f"a field repeats an earlier entry: {extra}. Carry the value over, "
        "or add it to ALLOWED with the WCAG 3.3.7 exception it falls under."
    )


def test_every_allowed_repeat_still_exists():
    gone = sorted(set(ALLOWED) - _found())
    assert not gone, f"remove from ALLOWED: {gone}"


def test_sign_up_hands_its_email_on():
    verify = (WEB / "pages" / "signup" / "verify.page.ts").read_text(encoding="utf-8")
    signup = (WEB / "pages" / "signup" / "signup.page.ts").read_text(encoding="utf-8")
    assert "SignupState" in verify and ".email()" in verify
    assert "this.state.email()" in signup


def test_the_checks_see_a_repeat():
    """The patterns catch what they are for."""
    assert _REPEAT_FIELD.search('<input formControlName="confirm_email" />')
    assert _REPEAT_FIELD.search('<input name="emailAgain" />')
    assert not _REPEAT_FIELD.search('<input formControlName="email" />')
    assert _SAME_AS.search("{ validators: sameAs('email', 'email2') }")
