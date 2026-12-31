"""An open chat shows the end of a job it started without a question
(CHAT-FAIL-37): the running app finds the ended job by itself, sends the
line on the chat's stream and keeps it for a reload. No network."""

from __future__ import annotations

import time

import pytest

from stonks.app import assistant_job_reports
from stonks.app.lab_jobs import FINISH_NOTICE_KINDS, SILENT_KINDS
from stonks.assistant.fake import FakeChatModel, Script, call
from tests.integration.app.multiuser.test_assistant_chat_api import _send, _wait, _wire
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


def test_a_chat_shows_how_its_backtest_ended(app, client, people, model, monkeypatch):
    monkeypatch.setattr(assistant_job_reports, "FOLLOW_SECONDS", 0.05)
    alice = people["alice"]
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
        [Script(calls=(call("run_backtest", args, id="b1"),)), Script(text="It runs now.")],
        text="backtest momentum on UP.US",
        toolCategories=["lab"],
        mode="auto",
    )
    cid = detail["id"]
    url = f"/api/assistant/conversations/{cid}"
    found: list[dict] = []
    end = time.monotonic() + 60
    while not found and time.monotonic() < end:
        last = client.get(url, headers=alice["headers"]).json()["messages"][-1]
        found = [n for n in last["meta"].get("notices", []) if n["kind"] == "job_finished"]
        time.sleep(0.05)
    (line,) = found
    assert line["data"]["jobKind"] == "backtest" and line["data"]["subject"] == "Momentum"
    assert line["data"]["status"] in ("succeeded", "failed")
    sent = [w["value"] for w in _wire(app, cid) if w.get("name") == "stonks.notice"]
    assert [n["data"]["jobId"] for n in sent if n["kind"] == "job_finished"] == [
        line["data"]["jobId"]
    ]
    # the next question tells the model that the job ended
    model.turns = [Script(text="Let me look.")]
    asked = _send(client, alice["headers"], cid, "How did it go?", "c-00000009").json()
    _wait(app, asked["turn"]["id"])
    said = [m.content for m in model.requests[-1][0] if m.role == "system"]
    assert any(line["data"]["jobId"] in text for text in said)


def test_every_job_kind_tells_or_says_why_not(app):
    """A new job kind joins FINISH_NOTICE_KINDS, or SILENT_KINDS with a reason."""
    kinds = set(app.state.services.jobs.kinds)
    assert kinds, "no job kind is registered"
    assert not set(FINISH_NOTICE_KINDS) & set(SILENT_KINDS)
    assert kinds - set(FINISH_NOTICE_KINDS) - set(SILENT_KINDS) == set()
    assert (set(FINISH_NOTICE_KINDS) | set(SILENT_KINDS)) - kinds == set()
