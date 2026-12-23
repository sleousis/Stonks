"""Chat safety rows checked without the app (design section 12):

- CHAT-SAFE-17: only the model clients make outbound requests, to the
  configured server; the tools run in process, so no URL from the person or
  the model is ever fetched.
- CHAT-SAFE-18: the system prompt and the built-in skills hold no secrets,
  roles or permission maps; authorization stays in the REST routes.
- CHAT-SAFE-21, CHAT-SAFE-22: the draft refusals for halts and live stages.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from stonks.app.assistant_draft_guard import halt_refusal, stage_refusal
from stonks.assistant.prompt import CHAT_RULES, SYSTEM_PROMPT, chat_system_prompt
from stonks.assistant.skills import BUILTINS
from stonks.auth.policy import Permission
from stonks.production.halts import trip_halt
from stonks.store.state import SqliteState

ROOT = Path(__file__).resolve().parents[3] / "src" / "stonks"

#: Assistant modules allowed an HTTP client: the model clients only.
MODEL_CLIENTS = {"model.py", "ollama.py", "model_server.py"}
_OUTBOUND = re.compile(r"^\s*(import|from)\s+(httpx2?|requests|aiohttp|urllib\.request)\b", re.M)


def test_only_the_model_clients_reach_the_network():
    files = [*(ROOT / "assistant").rglob("*.py"), *(ROOT / "app").glob("assistant*.py")]
    outbound = {f.name for f in files if _OUTBOUND.search(f.read_text(encoding="utf-8"))}
    assert outbound - {"tools.py"} <= MODEL_CLIENTS
    # the tools call the REST routes in process, never over a network
    tools = (ROOT / "assistant" / "tools.py").read_text(encoding="utf-8")
    assert set(re.findall(r"httpx2\.(\w+Transport)", tools)) == {"ASGITransport"}


_SECRET = re.compile(
    r"sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}|[A-Z2-7]{32,}"
)


def _texts() -> list[str]:
    return [SYSTEM_PROMPT, CHAT_RULES, *(s.description + "\n" + s.body for s in BUILTINS.values())]


def test_the_prompt_and_skills_hold_no_secrets_roles_or_permissions():
    for text in _texts():
        assert not _SECRET.search(text)
        low = text.lower()
        for word in ("role", "viewer", "trader", "permission", "scope"):
            assert not re.search(rf"\b{word}s?\b", low), word
        for permission in Permission:
            assert permission.value.lower() not in low, permission.value


def test_the_chat_prompt_is_the_same_for_every_person():
    """No role or permission is put into the prompt per person: the same
    text for everyone, before the per-turn context."""
    assert chat_system_prompt() == SYSTEM_PROMPT + CHAT_RULES


# ---- the draft refusals -------------------------------------------------------------------


@pytest.fixture
def state(tmp_path):
    from stonks.accounts import PortfolioRepository, Role, Scope
    from tests.integration.auth.helpers import add_user

    path = tmp_path / "state.sqlite"
    with SqliteState(path) as st:
        st.migrate()
    uid = add_user(path, "a@example.com", Role.TRADER)
    with SqliteState(path) as st:
        repo = PortfolioRepository(st)
        pid = repo.create(Scope(user_id=uid, role=Role.TRADER), name="Book", initial_cash=1000.0).id
        st.execute("UPDATE portfolios SET id = 'pf1' WHERE id = ?", [pid])
        yield st


def _day():
    from datetime import date

    return date(2026, 4, 2)


def test_no_halt_no_refusal(state):
    assert halt_refusal(state, "pf1", "buy", _day()) is None


def test_a_buys_only_halt_refuses_buys_and_lets_sells_through(state):
    trip_halt(state, "drawdown", reason="down 20%", actor="user:t", portfolio_id="pf1", halt="buys")
    refusal = halt_refusal(state, "pf1", "buy", _day())
    assert refusal is not None and refusal.code == "halted"
    assert "circuit breaker (drawdown)" in refusal.message and "down 20%" in refusal.message
    assert halt_refusal(state, "pf1", "sell", _day()) is None


def test_a_halt_check_that_fails_refuses():
    class Broken:
        def sql(self, *_a, **_k):
            raise RuntimeError("locked")

    refusal = halt_refusal(Broken(), "pf1", "buy", _day())  # type: ignore[arg-type]
    assert refusal is not None and refusal.code == "halt_check_failed"


@pytest.mark.parametrize(
    ("stage", "real_money", "side", "needs"),
    [
        ("sim_paper", False, "buy", None),
        ("broker_paper", False, "buy", None),
        ("gateway_readonly", False, "sell", "broker_paper"),
        ("broker_paper", True, "buy", "live_small"),
        ("broker_paper", True, "sell", None),
        ("live_small", True, "buy", None),
        ("live_scale", True, "buy", None),
    ],
)
def test_the_stage_rule_is_the_live_stage_guard(state, stage, real_money, side, needs):
    if stage != "sim_paper":
        _move(state, stage)
    refusal = stage_refusal(state, "pf1", side, real_money=real_money)
    if needs is None:
        assert refusal is None
    else:
        assert refusal is not None and refusal.code == "stage_refused"
        assert stage in refusal.message and needs in refusal.message
        assert refusal.extensions == {"stage": stage, "needs": needs}


def _move(state, stage: str) -> None:
    state.execute(
        "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction, actor,"
        " reason, gate_report_json, created_at) VALUES ('pf1', 'sim_paper', ?, 'promote',"
        " 'user:t', 't', '{}', '2026-01-01')",
        [stage],
    )
    state.execute("UPDATE portfolios SET live_stage = ? WHERE id = 'pf1'", [stage])
