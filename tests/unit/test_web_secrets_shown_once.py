"""Secrets (API tokens, recovery codes, the second factor's secret, webhook
signing secrets, passwords) are shown once by the console's one-time box,
never in a toast, a console log or a URL (REQ-UX-SEC-2). A scan of the
console's source: the arguments of every toast, console and navigation call
may name a secret's label in text, never pass its value."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "web" / "src" / "app"
_CALL = re.compile(
    r"\b(?:toasts?\.\w+|console\.\w+|navigate|navigateByUrl|window\.open|location\.assign)\("
)
_STRING = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`")
#: A value that is a secret, unless only its label (``token.name``) is read.
_SECRET = re.compile(
    r"\b(token|secret|signing_secret|recovery_codes|codes|password|new_password|totp)\b"
    r"(?!\s*\.\s*(?:name|id|kind|label|created_at|expires_at)\b)(?!\s*:)"
)


def _calls(source: str) -> list[str]:
    out: list[str] = []
    for match in _CALL.finditer(source):
        depth, i = 1, match.end()
        while i < len(source) and depth:
            depth += {"(": 1, ")": -1}.get(source[i], 0)
            i += 1
        out.append(source[match.end() : i - 1])
    return out


def _leaks(source: str) -> list[str]:
    return [args for args in _calls(source) if _SECRET.search(_STRING.sub("''", args))]


def _sources() -> list[Path]:
    return [p for p in WEB.rglob("*.ts") if not p.name.endswith(".spec.ts")]


def test_the_scan_sees_the_console_source():
    assert len(_sources()) > 50


@pytest.mark.parametrize(
    "source",
    [
        "this.toasts.success(t('Token {t}', { t: created.token }));",
        "console.log(codes);",
        "this.router.navigate(['/x'], { queryParams: { k: this.secret() } });",
    ],
)
def test_the_scan_catches_a_secret_value(source):
    assert _leaks(source)


@pytest.mark.parametrize(
    "source",
    [
        "this.toasts.success(t('Token \"{name}\" created. Copy it now.', { name: created.info.name }));",
        "this.toasts.success(t('Revoked \"{name}\".', { name: token.name }));",
        "this.toasts.info(t('Select the secret and copy it.'));",
    ],
)
def test_labels_and_plain_text_pass(source):
    assert not _leaks(source)


def test_no_toast_console_line_or_url_carries_a_secret():
    found = {
        str(path.relative_to(WEB)): leaks
        for path in _sources()
        if (leaks := _leaks(path.read_text(encoding="utf-8")))
    }
    assert not found, found
