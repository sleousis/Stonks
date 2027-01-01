"""The assistant's tests of a strategy count like anyone's, and a bad one is
never left out (REQ-FLOW-AI-4, -5, -6)."""

from __future__ import annotations

import base64

import pytest

from stonks.app.assistant_looks import ASK_FROM, AssistantLooks
from stonks.assistant.figures.facts import ToolData
from stonks.auth import ApiScope, Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.lab.lineage import LineageStore
from tests.integration.app.multiuser.test_studio_files_api import _flow
from tests.integration.app.multiuser.test_studio_flow_api import _Caller


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    key = base64.b64encode(b"k" * 32).decode()
    monkeypatch.setenv("STONKS_SECRET_KEYS", f"k1:{key}")


@pytest.fixture
def alice(client, people):
    return _Caller(client, people["alice"]["headers"])


@pytest.fixture
def looks(client, people):
    who = Principal(
        user_id=people["alice"]["id"],
        kind="human",
        role=people["alice"]["role"],
        scopes=frozenset({ApiScope.READ, ApiScope.LAB}),
        via="assistant",
        mfa_fresh=False,
    )
    return AssistantLooks(client.app.state.services.context, who)


def _by_the_assistant(client, people, job_id: str) -> None:
    """The chat made this job."""
    with client.app.state.services.context.state() as state:
        state.execute(
            "INSERT INTO assistant_created_objects (user_id, conversation_id, kind, object_id,"
            " tool_call_id, created_at) VALUES (?, 'conv_looks', 'job', ?, 'call_1', ?)",
            [people["alice"]["id"], job_id, SYSTEM_CLOCK.now().isoformat()],
        )


def _job_of(alice, draft: str) -> str:
    return alice.send("GET", f"/api/studio/drafts/{draft}/jobs")["backtest"]["job"]["id"]


def test_the_count_is_said_before_a_test_and_nothing_for_other_tools(alice, looks):
    draft = alice.draft(spec={}, flow=_flow("UP.US", "DOWN.US"))
    assert looks.before("get_draft_flow", {"draft_id": draft}) is None
    first = looks.before("run_draft_backtest", {"draft_id": draft})
    assert "so far: 0." in first.en and "ως τώρα: 0." in first.el and not first.must_ask
    alice.backtest(draft)
    again = looks.before("run_draft_backtest", {"draft_id": draft})
    assert "so far: 1." in again.en and "24 hours: 0." in again.en


def test_every_test_it_ran_stands_under_the_figures(client, people, alice, looks):
    draft = alice.draft(spec={}, flow=_flow("UP.US", "DOWN.US"))
    alice.backtest(draft)
    job = _job_of(alice, draft)
    _by_the_assistant(client, people, job)
    said = looks.after([ToolData("c1", "run_draft_backtest", {"draft_id": draft}, {"id": job})])
    assert "so far: 1." in said.en and "luck" in said.en and "τύχη" in said.el
    result = alice.send("GET", f"/api/jobs/{job}")["result"]
    assert f"return {result['final_return'] * 100:+.1f}%" in said.en
    assert looks.after([ToolData("c1", "list_portfolios", {}, {})]) is None


def test_another_persons_strategy_gives_away_no_count(client, people, looks):
    bob = _Caller(client, people["bob"]["headers"])
    draft = bob.draft(spec={}, flow=_flow("UP.US", "DOWN.US"))
    assert looks.before("run_draft_backtest", {"draft_id": draft}) is None


def test_after_ten_of_its_own_in_a_day_it_asks_again(client, people, alice, looks, monkeypatch):
    draft = alice.draft(spec={}, flow=_flow("UP.US", "DOWN.US"))
    monkeypatch.setattr(AssistantLooks, "_mine", lambda *_: ASK_FROM - 1)
    assert not looks.before("run_draft_backtest", {"draft_id": draft}).must_ask
    monkeypatch.setattr(AssistantLooks, "_mine", lambda *_: ASK_FROM)
    assert looks.before("run_draft_backtest", {"draft_id": draft}).must_ask


def test_only_its_own_looks_of_the_last_day_are_its_own(client, people, alice, looks):
    draft = alice.draft(spec={}, flow=_flow("UP.US", "DOWN.US"))
    alice.backtest(draft)
    job = _job_of(alice, draft)
    said = looks.before("run_draft_backtest", {"draft_id": draft})
    assert "24 hours: 0." in said.en, "the person ran that one"
    _by_the_assistant(client, people, job)
    assert "24 hours: 1." in looks.before("run_draft_backtest", {"draft_id": draft}).en
    with client.app.state.services.context.state() as state:
        state.execute("UPDATE assistant_created_objects SET created_at = '2020-01-01'")
    assert "24 hours: 0." in looks.before("run_draft_backtest", {"draft_id": draft}).en


def test_what_the_author_of_a_copied_strategy_saw_is_counted(client, alice, looks):
    draft = alice.draft(spec={}, flow=_flow("UP.US", "DOWN.US"))
    with client.app.state.services.context.state() as state:
        line = state.sql("SELECT lineage_id FROM strategy_drafts WHERE id = ?", [draft])[0][0]
        LineageStore(state).keep_copied(line, looks=7, tries=30)
    assert "so far: 7." in looks.before("run_draft_backtest", {"draft_id": draft}).en
