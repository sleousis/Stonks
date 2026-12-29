"""A lab job started from chat goes through the normal job queue and its
fairness cap (CHAT-TOOL-19): with the person's queue full it is refused as
"Queued behind N jobs" and no other job starts. The real in-process MCP
bridge and a scripted model: no network."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest

from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.lab.governance import LabFairnessSettings
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_lab_tools import _turn

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"


@pytest.fixture
def model(app) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    return fake  # the default bridge: the real MCP tools over the in-process API


def _jobs(settings, owner: str) -> int:
    with SqliteState(settings.state.path) as state:
        return int(state.sql("SELECT COUNT(*) AS n FROM jobs WHERE owner_id = ?", [owner])[0]["n"])


def test_a_backtest_from_chat_with_a_full_queue_is_queued_behind_n_jobs(
    app, client, people, model, settings
):
    settings.lab.fairness = LabFairnessSettings(max_running=1, max_queued=1)
    alice = people["alice"]
    with SqliteState(settings.state.path) as state:
        for _ in range(2):
            state.execute(
                "INSERT INTO jobs (id, kind, params_json, status, progress, created_at, owner_id)"
                " VALUES (?, 'lab_run', '{}', 'queued', 0, ?, ?)",
                [uuid.uuid4().hex, datetime.now(UTC).isoformat(), alice["id"]],
            )
    before = _jobs(settings, alice["id"])
    args = {
        "class_path": MOMENTUM,
        "universe": ["UP.US"],
        "start": "2025-10-01",
        "end": "2026-01-01",
    }
    detail = _turn(
        client,
        app,
        alice["headers"],
        model,
        [Script(calls=(call("run_backtest", args, id="b1"),)), Script(text="It waits.")],
        text="backtest momentum on UP.US",
        toolCategories=["lab"],
        mode="auto",
    )
    (row,) = [json.loads(m["content"]) for m in detail["messages"] if m["role"] == "tool"]
    assert row["ok"] is False, row
    assert row["error"].startswith("Queued behind 2 jobs, so this was not started."), row
    assert _jobs(settings, alice["id"]) == before  # nothing else started or queued
