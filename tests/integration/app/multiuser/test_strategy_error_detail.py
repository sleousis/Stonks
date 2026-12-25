"""Who reads what about a strategy that fails, and where a code draft's
source may go (REQ-STRAT-XC-2, REQ-STRAT-SEC-7, REQ-STRAT-SEC-8)."""

from __future__ import annotations

import sys
from datetime import date

import pytest
import structlog

from stonks.app.studio import USER_MODULE_PREFIX
from stonks.assistant.fake import Script, call
from stonks.lifecycle.retrain import FIT_FAILED_MESSAGE
from stonks.registry.versions import ModelVersionRegistry
from stonks.strategies.examples.momentum import Momentum
from tests.integration.app.multiuser.test_assistant_api import (
    _conversation,
    _say,
    model,  # noqa: F401 (fixture)
)
from tests.integration.app.test_studio import GOOD_CODE, TREND

MARK = "my_secret_edge_4711"
SECRET_CODE = GOOD_CODE + f"\n# {MARK}\n"
RAW = "/srv/private/path.csv"
RAISES = SECRET_CODE.replace('return float(self.params["edge"])', f"raise RuntimeError({RAW!r})")
WINDOW = {"universe": ["UP.US"], "start": "2025-11-01", "end": "2026-04-01"}


@pytest.fixture(autouse=True)
def _code_on(settings):
    settings.api.allow_code_strategies = True
    yield
    for name in [m for m in sys.modules if m.startswith(USER_MODULE_PREFIX)]:
        del sys.modules[name]


def _draft(client, who, source: str) -> str:
    body = {"name": "mine", "kind": "code", "source_code": source, "spec": {}}
    resp = client.post("/api/studio/drafts", json=body, headers=who["headers"])
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_only_an_admin_reads_the_raw_error_of_a_code_draft(client, people):
    alice, ada = people["alice"], people["ada"]
    draft = _draft(client, alice, RAISES)
    path = f"/api/studio/drafts/{draft}"
    line = RAISES.splitlines().index(f"        raise RuntimeError({RAW!r})") + 1

    mine = client.post(f"{path}/validate", json={}, headers=alice["headers"])
    body = mine.json()
    assert body["valid"] is False
    assert RAW not in mine.text
    assert body["error_detail"] is None
    (issue,) = body["issues"]
    assert f"RuntimeError on line {line} of the code" in issue["message"]
    raw = client.post(f"{path}/validate", json={}, headers=ada["headers"]).json()
    assert RAW in raw["error_detail"]
    assert raw["issues"] == body["issues"]

    for suffix, sent in (("/backtests", WINDOW), ("/register", {})):
        refused = client.post(path + suffix, json=sent, headers=alice["headers"])
        assert refused.status_code == 422, refused.text
        assert RAW not in refused.text
        assert "error_detail" not in refused.json()
        shown = client.post(path + suffix, json=sent, headers=ada["headers"]).json()
        assert RAW in shown["error_detail"]
        assert RAW not in shown["detail"]


def test_a_code_job_that_fails_keeps_the_raw_error_for_admins(app, client, people):
    """The smoke check passes, then the code fails on the lake's tickers."""
    source = SECRET_CODE.replace(
        'return float(self.params["edge"])',
        f"if ticker == 'UP.US':\n            raise RuntimeError({RAW!r})\n        return 0.01",
    )
    alice = people["alice"]
    draft = _draft(client, alice, source)
    started = client.post(
        f"/api/studio/drafts/{draft}/backtests", json=WINDOW, headers=alice["headers"]
    )
    assert started.status_code == 202, started.text
    job_id = started.json()["id"]
    app.state.services.jobs.wait(job_id, timeout=120)
    mine = client.get(f"/api/jobs/{job_id}", headers=alice["headers"])
    assert mine.json()["status"] == "failed", mine.text
    assert RAW not in mine.text
    assert "RuntimeError on line" in mine.json()["error"]
    admins = client.get(f"/api/jobs/{job_id}", headers=people["ada"]["headers"]).json()
    assert RAW in admins["error_detail"]


def test_a_code_draft_is_read_by_its_writer_and_admins_only(client, people):
    draft = _draft(client, people["alice"], SECRET_CODE)
    path = f"/api/studio/drafts/{draft}"
    for name in ("alice", "ada"):
        assert MARK in client.get(path, headers=people[name]["headers"]).text
    for name in ("bob", "vic"):
        refused = client.get(path, headers=people[name]["headers"])
        assert refused.status_code == 404
        assert MARK not in refused.text
        listed = client.get("/api/studio/drafts", headers=people[name]["headers"])
        assert listed.json()["total"] == 0


def test_code_source_never_reaches_logs_or_notifications(app, client, people):
    alice = people["alice"]
    with structlog.testing.capture_logs() as logs:
        good = _draft(client, alice, SECRET_CODE)
        bad = _draft(client, alice, RAISES)
        broken = _draft(client, alice, f"def {MARK}(:\n")
        for draft in (good, bad, broken):
            path = f"/api/studio/drafts/{draft}"
            client.post(f"{path}/validate", json={}, headers=alice["headers"])
            client.post(f"{path}/register", json={}, headers=alice["headers"])
        job = client.post(
            f"/api/studio/drafts/{good}/backtests", json=WINDOW, headers=alice["headers"]
        ).json()
        app.state.services.jobs.wait(job["id"], timeout=120)
    assert any(e["event"] == "studio.draft_registered" for e in logs)
    assert MARK not in repr(logs)
    assert "class AlwaysUp" not in repr(logs)
    with app.state.services.context.state() as state:
        # the draft and its earlier versions hold the code, both read by its owner only
        tables = [
            r[0]
            for r in state.sql("SELECT name FROM sqlite_master WHERE type = 'table'")
            if r[0] not in ("strategy_drafts", "draft_revisions")
        ]
        holding = [t for t in tables if any(MARK in repr(tuple(r)) for r in state.sql(
            f'SELECT * FROM "{t}"'))]  # fmt: skip
    assert holding == []  # notifications, audit rows, jobs, strategies: none holds it


def test_the_assistant_never_reads_code_source(client, people, model):  # noqa: F811
    """An admin's assistant could otherwise read everyone's code."""
    draft = _draft(client, people["alice"], RAISES)
    for name in ("alice", "ada"):
        headers = people[name]["headers"]
        model.turns = [
            Script(calls=(call("enable_tool_category", {"category": "studio"}),)),
            Script(calls=(call("list_drafts"),)),
            Script(calls=(call("get_draft", {"draft_id": draft}),)),
            Script(calls=(call("validate_draft", {"draft_id": draft}),)),
            Script(text="Seen."),
        ]
        events = _say(client, headers, _conversation(client, headers), "look at my drafts")
        results = [e["data"] for e in events if e["kind"] == "tool_result"]
        assert len(results) == 4
        assert all(r["ok"] for r in results), results
        assert draft in repr(results)
        assert MARK not in repr(events)
        assert RAW not in repr(events)


def test_only_an_admin_reads_the_raw_error_of_a_refit(app, client, people):
    with app.state.services.context.state() as state:
        registry = app.state.services.context.registry_on(state)
        sid = registry.register(Momentum({"lookback_days": 20}), reports=[])
        versions = ModelVersionRegistry.on(registry)
        number, rel, _ = versions.next_version(sid)
        for error in (FIT_FAILED_MESSAGE, f"OSError: {RAW}"):  # the last: an old log row
            versions.record_failure(
                sid,
                number,
                rel,
                train_start=date(2024, 1, 1),
                train_end=date(2025, 1, 1),
                error=error,
                error_detail=f"OSError: {RAW}",
                actor="test",
            )
            number, rel, _ = versions.next_version(sid)
        state.execute("UPDATE model_versions SET error = ? WHERE error IS NOT NULL",
                      [FIT_FAILED_MESSAGE])  # fmt: skip
    for tail in ("versions", "versions/history"):
        path = f"/api/strategies/{sid}/{tail}"
        mine = client.get(path, headers=people["alice"]["headers"])
        assert mine.status_code == 200
        assert FIT_FAILED_MESSAGE in mine.text
        assert RAW not in mine.text
        assert RAW in client.get(path, headers=people["ada"]["headers"]).text


def test_a_strategy_that_cannot_be_loaded_is_one_plain_sentence(app, client, people):
    with app.state.services.context.state() as state:
        registry = app.state.services.context.registry_on(state)
        sid = registry.register(Momentum({"lookback_days": 20}), reports=[])
        state.execute("UPDATE strategies SET artifact_path = '../evil' WHERE id = ?", [sid])
    body = {"strategy": {"strategy_id": sid}, **WINDOW}
    mine = client.post("/api/lab/backtests", json=body, headers=people["alice"]["headers"])
    if mine.status_code == 202:
        app.state.services.jobs.wait(mine.json()["id"], timeout=60)
        path = f"/api/jobs/{mine.json()['id']}"
        seen = client.get(path, headers=people["alice"]["headers"]).json()
        text, raw = seen["error"], client.get(path, headers=people["ada"]["headers"]).json()
    else:
        assert mine.status_code == 409, mine.text
        text = mine.json()["detail"]
        raw = client.post("/api/lab/backtests", json=body, headers=people["ada"]["headers"]).json()
    assert text == (
        f"The saved files of strategy {sid!r} could not be loaded. "
        "Ask an admin to look at the details."
    )
    assert "outside its artifact folder" in raw["error_detail"]


def test_a_rule_draft_still_says_what_is_wrong(client, people):
    resp = client.post(
        "/api/studio/drafts",
        json={"name": "r", "spec": {**TREND, "indicators": []}},
        headers=people["alice"]["headers"],
    )
    checked = client.post(
        f"/api/studio/drafts/{resp.json()['id']}/validate",
        json={},
        headers=people["alice"]["headers"],
    ).json()
    assert checked["valid"] is False
    assert checked["issues"][0]["path"]
    assert checked["error_detail"] is None
