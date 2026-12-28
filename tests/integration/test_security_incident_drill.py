"""The lost-device and break-in drill (REQ-QUAL-THR-4).

Runs the commands of steps 1 to 3 as ``docs/runbooks/security-incident.md``
shows them, on a scratch install with people signed in, tokens and a linked
Telegram chat, and checks that trading is stopped and every way in is dead.
"""

from __future__ import annotations

import re
import shlex
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from stonks.accounts import Role
from stonks.auth.errors import NotAuthenticated
from stonks.auth.passwords import PasswordHasher
from stonks.cli import RESET_ALL_PHRASE, app
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import (
    FAST_HASHER,
    Clock,
    add_user,
    enrol,
    make_service,
    session_principal,
)

RUNBOOK = Path(__file__).resolve().parents[2] / "docs" / "runbooks" / "security-incident.md"
PEOPLE = {
    "ann@example.com": Role.ADMIN,
    "bob@example.com": Role.TRADER,
    "vic@example.com": Role.VIEWER,
}
PLACEHOLDER = "you@example.com"
NEW_PASSWORD = "a different long passphrase"
LIMIT_SECONDS = 15 * 60


def commands(step: int) -> list[list[str]]:
    """The shell commands under ``## <step>.``, without ``uv run stonks``."""
    text = RUNBOOK.read_text(encoding="utf-8")
    [section] = re.findall(rf"^## {step}\. .*?(?=^## )", text, re.M | re.S)
    lines = [
        ln for block in re.findall(r"```bash\n(.*?)```", section, re.S) for ln in block.splitlines()
    ]
    words = [shlex.split(line) for line in lines if line.strip()]
    assert all(w[:3] == ["uv", "run", "stonks"] for w in words)
    return [w[3:] for w in words]


@pytest.fixture
def install(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("STONKS_AUTH_PASSWORD", NEW_PASSWORD)
    monkeypatch.setattr(PasswordHasher, "from_settings", lambda _settings: FAST_HASHER)
    monkeypatch.setattr("stonks.cli_common.interactive", lambda: True)
    (tmp_path / "data").mkdir()
    path = tmp_path / "data" / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


def test_the_first_three_steps_stop_trading_and_end_every_way_in(install):
    clock = Clock()
    auth = make_service(install, clock=clock)
    sessions, tokens = [], []
    for n, (email, role) in enumerate(PEOPLE.items()):
        uid = add_user(install, email, role)
        session, _, _ = enrol(auth, email, clock)
        sessions.append(session.token)
        _, token = auth.create_token(session_principal(uid, role), name="client", scopes=["read"])
        tokens.append(token)
        with SqliteState(install) as state:
            state.execute(
                "INSERT INTO telegram_links (user_id, chat_id, linked_at) VALUES (?, ?, ?)",
                [uid, str(100 + n), clock().isoformat()],
            )
    for session, token in zip(sessions, tokens, strict=True):
        auth.session(session, unsafe=False)
        auth.principal_for_bearer(token)

    runner, ran = CliRunner(), []
    started = time.monotonic()
    for step in (1, 2, 3):
        for command in commands(step):
            for email in PEOPLE if PLACEHOLDER in command else [PLACEHOLDER]:
                args = [email if word == PLACEHOLDER else word for word in command]
                result = runner.invoke(app, args, input=f"{RESET_ALL_PHRASE}\n")
                assert result.exit_code == 0, f"{args}: {result.output}"
                ran.append(" ".join(args[:2]))
    elapsed = time.monotonic() - started

    assert ran == ["halts kill", "users list", *["users reset-password"] * 3, "users reset-2fa"]
    assert elapsed < LIMIT_SECONDS
    for session, token in zip(sessions, tokens, strict=True):
        with pytest.raises(NotAuthenticated):
            auth.session(session, unsafe=False)
        with pytest.raises(NotAuthenticated):
            auth.principal_for_bearer(token)
    with SqliteState(install) as state:
        [halt] = state.sql("SELECT scope, halt, cleared_at FROM risk_halts")
        assert (halt["scope"], halt["cleared_at"]) == ("global", None)
        assert not state.sql("SELECT 1 FROM telegram_links")
        actions = {r["action"] for r in state.sql("SELECT action FROM audit_log")}
    assert {"auth.password.reset", "auth.mfa.reset"} <= actions
    # The new password is enough to start again, the old code app is not asked for.
    for email in PEOPLE:
        assert auth.login(email, NEW_PASSWORD, ip="10.0.0.9").next_step == "enrol"


def test_the_runbook_keeps_the_order_of_the_steps():
    headings = re.findall(r"^## (\d)\. (.+)$", RUNBOOK.read_text(encoding="utf-8"), re.M)
    assert headings == [
        ("1", "Stop trading"),
        ("2", "Sign out every session"),
        ("3", "Revoke tokens"),
        ("4", "Change keys"),
        ("5", "Check orders and the audit log"),
        ("6", "Resume"),
    ]
