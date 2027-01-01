"""Export, the remote-model acceptance, metrics, shared cases, the default
model gate, the @ picker and the purge (CHAT-PRIV-1, CHAT-OBS-5,
CHAT-OBS-6, CHAT-OBS-8, CHAT-CONV-11, CHAT-DATA-*). Scripted model."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from stonks.app import assistant_chat_admin
from stonks.assistant.evals import suite_names
from stonks.assistant.fake import FakeChatModel, Script
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import _chat, _send, _wait
from tests.integration.app.stepup import allow_step_up
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant"


@pytest.fixture
def admin_headers(app, people) -> dict[str, str]:
    allow_step_up(app)  # admin settings need a fresh second factor
    return people["ada"]["headers"]


@pytest.fixture
def model(app, tmp_path) -> FakeChatModel:
    services = app.state.services
    cfg = services.context.settings.assistant
    cfg.base_url = "http://model.local/v1"
    cfg.auto_titles = False
    cfg.attachments.dir = tmp_path / "attachments"
    fake = FakeChatModel()
    services.assistant.model_factory = lambda c: fake
    services.assistant.bridge_factory = lambda a, p: FakeBridge()
    return fake


def _answered(app, client, headers, model, text="Account U12345678 holds 3 AAPL.") -> str:
    model.turns = [Script(text=text)]
    cid = _chat(client, headers)
    tid = _send(client, headers, cid, "what do I hold", "c-00000001").json()["turn"]["id"]
    _wait(app, tid)
    return cid


def test_export_one_chat_and_everything(app, client, people, model):
    alice = people["alice"]["headers"]
    cid = _answered(app, client, alice, model)
    md = client.get(f"{API}/conversations/{cid}/export?format=md", headers=alice)
    assert md.status_code == 200 and "*****5678" in md.text and "U12345678" not in md.text
    js = client.get(f"{API}/conversations/{cid}/export?format=json", headers=alice).json()
    assert [m["role"] for m in js["messages"]][:2] == ["user", "assistant"]
    assert (
        client.get(
            f"{API}/conversations/{cid}/export", headers=people["bob"]["headers"]
        ).status_code
        == 404
    )
    whole = client.get(f"{API}/export", headers=alice)
    assert whole.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(whole.content)).namelist()
    assert f"chats/{cid}.json" in names and "prefs.json" in names


def test_a_remote_model_waits_for_an_admin(app, client, people, model, admin_headers):
    services = app.state.services
    services.context.settings.assistant.base_url = "http://8.8.8.8:11434/v1"
    alice = people["alice"]["headers"]
    status = client.get(f"{API}/status", headers=alice).json()
    assert status["remoteModel"] == {"host": "8.8.8.8", "accepted": False}
    cid = _chat(client, alice)
    refused = _send(client, alice, cid, "hi", "c-00000001")
    assert refused.status_code == 409 and refused.json()["code"] == "remote_model"
    denied = client.post(
        f"{API}/admin/remote-model/accept", json={"host": "8.8.8.8"}, headers=alice
    )
    assert denied.status_code == 403
    ok = client.post(
        f"{API}/admin/remote-model/accept", json={"host": "8.8.8.8"}, headers=admin_headers
    )
    assert ok.status_code in (200, 204), ok.text
    assert client.get(f"{API}/status", headers=alice).json()["remoteModel"]["accepted"] is True


def test_metrics_cases_and_promotion(app, client, people, model, admin_headers, settings):
    alice = people["alice"]["headers"]
    cid = _answered(app, client, alice, model)
    answer = client.get(f"{API}/conversations/{cid}", headers=alice).json()["messages"][-1]
    put = client.put(
        f"{API}/messages/{answer['id']}/feedback",
        json={"rating": "down", "note": "wrong", "shareForReview": True},
        headers=alice,
    )
    assert put.status_code == 200, put.text
    rows = client.get(f"{API}/admin/metrics", headers=admin_headers).json()["rows"]
    assert rows and rows[0]["turns"] >= 1 and rows[0]["thumbsDownRate"] == 1.0
    # CHAT-PERF-14: the loaded model's first words, with no verdict on one answer
    assert rows[0]["warmAnswers"] >= 1 and rows[0]["warmOnGoal"] is None
    assert rows[0]["warmTtftP95Ms"] >= rows[0]["warmTtftP50Ms"] >= 0
    cases = client.get(f"{API}/admin/cases", headers=admin_headers).json()
    assert len(cases) == 1 and cases[0]["status"] == "new"
    # the admin reviews it first: scrubbed text, the model and the prompt version
    case = client.get(f"{API}/admin/cases/{cases[0]['id']}", headers=admin_headers).json()
    assert [m["role"] for m in case["messages"]][:2] == ["user", "assistant"]
    assert "U12345678" not in json.dumps(case) and "*****5678" in json.dumps(case)
    assert case["model"] and case["promptVersion"]
    assert client.get(f"{API}/admin/cases/{cases[0]['id']}", headers=alice).status_code == 403
    assert client.get(f"{API}/admin/cases/case_none", headers=admin_headers).status_code == 404
    promoted = client.post(
        f"{API}/admin/cases/{cases[0]['id']}/promote",
        json={"reason": "by hand"},
        headers=admin_headers,
    )
    assert promoted.status_code == 200 and promoted.json()["status"] == "promoted"
    from pathlib import Path

    saved = (
        Path(settings.state.path).parent / "assistant" / "evals_cases" / f"{cases[0]['id']}.json"
    )
    assert "*****5678" in saved.read_text() and "U12345678" not in saved.read_text()
    assert client.get(f"{API}/admin/cases", headers=alice).status_code == 403


def test_the_answer_carries_its_speed_and_the_trace_its_versions(app, client, people, model):
    """CHAT-OBS-2 and CHAT-OBS-3: the answer's info popover figures, and the
    trace with the versions the turn ran with."""
    alice = people["alice"]["headers"]
    cid = _answered(app, client, alice, model, text="Your book holds 3 AAPL.")
    answer = client.get(f"{API}/conversations/{cid}", headers=alice).json()["messages"][-1]
    info = answer["meta"]["info"]
    assert isinstance(info["firstTokenMs"], int) and info["promptVersion"]
    turns = client.get(f"/api/assistant/conversations/{cid}/turns", headers=alice)
    assert turns.status_code == 200, turns.text
    row = turns.json()["items"][-1] if "items" in turns.json() else turns.json()[-1]
    assert row["catalog_version"] and row["prefs_version"] == 0
    assert row["grounding_outcome"] == "no_figures"  # "3" is too small to check
    trace = client.get(f"{API}/turns/{row['id']}/trace", headers=alice).json()
    assert trace["groundingOutcome"] == "no_figures" and trace["prefsVersion"] == 0
    assert trace["regenerated"] is False and trace["attachmentHashes"] == []


def test_eval_candidates_and_status_show_the_eval(client, people, admin_headers, model):
    """CHAT-OBS-8 and CHAT-OBS-9: the candidates list and the status's eval."""
    found = client.get(f"{API}/admin/eval-candidates", headers=admin_headers)
    assert found.status_code == 200, found.text
    assert all({"model", "passRate", "passes", "current"} <= set(c) for c in found.json())
    alice = people["alice"]["headers"]
    assert client.get(f"{API}/admin/eval-candidates", headers=alice).status_code == 403
    status = client.get(f"{API}/status", headers=alice).json()
    assert set(status["eval"]) >= {"verified", "lastRunAt", "passRate"}
    assert status["effectiveContext"] == status["contextTokens"]


def test_the_default_model_needs_an_eval(client, admin_headers, model):
    resp = client.post(
        f"{API}/admin/default-model", json={"model": "nope:1b"}, headers=admin_headers
    )
    assert resp.status_code == 409 and resp.json()["code"] == "eval_gate"


PASSED = {"pass_rate": 0.9, "tool_call_validity": 1.0, "run_at": "2026-12-01"}


def test_the_chosen_default_model_reaches_every_reader(
    app, client, people, admin_headers, model, monkeypatch, settings
):
    """The chat, the model slot, briefings and research read one setting, so
    none of them loads the old model beside the new default."""
    services = app.state.services
    config = services.context.base_settings.assistant
    other = next(m.model for m in config.models if m.model != config.model_name)
    entry = {**PASSED, "model": other, "source": "live", "case_names": sorted(suite_names())}
    monkeypatch.setattr(assistant_chat_admin, "load_baseline", lambda: [entry])
    resp = client.post(f"{API}/admin/default-model", json={"model": other}, headers=admin_headers)
    assert resp.status_code == 204, resp.text
    assert services.assistant_chat.config.model_name == other
    assert services.assistant.config.model_name == other
    assert services.context.settings.assistant.model_name == other
    with SqliteState(settings.state.path) as state:
        (row,) = state.sql("SELECT actor FROM audit_log WHERE target_id = 'assistant.model'")
    assert people["ada"]["id"] in row["actor"]


def test_one_easy_case_never_makes_a_model_the_default(client, admin_headers, model, monkeypatch):
    entry = {**PASSED, "pass_rate": 1.0, "model": "new:1b", "source": "live"}
    entry |= {"cases": 1, "case_names": ["prose_answer"]}
    monkeypatch.setattr(assistant_chat_admin, "load_baseline", lambda: [entry])
    resp = client.post(
        f"{API}/admin/default-model", json={"model": "new:1b"}, headers=admin_headers
    )
    assert resp.status_code == 409 and resp.json()["code"] == "eval_gate"
    found = client.get(f"{API}/admin/eval-candidates", headers=admin_headers).json()
    assert [(c["model"], c["passes"]) for c in found] == [("new:1b", False)]


def _stored_choice(settings, model: str, at: str) -> Path:
    path = Path(settings.state.path).parent / "assistant" / "default_model.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"model": model, "by": "user:x", "at": at}), encoding="utf-8")
    return path


def test_a_choice_kept_in_a_file_moves_into_the_setting_once(app, client, settings):
    chat = app.state.services.assistant_chat
    path = _stored_choice(settings, "other:1b", "2026-12-01T10:00:00+00:00")
    chat.adopt_stored_choice()
    assert chat.config.model_name == "other:1b"
    assert not path.exists() and path.with_suffix(".moved").exists()
    # a setting changed later than an old file is the newer choice
    _stored_choice(settings, "older:1b", "2026-11-01T10:00:00+00:00")
    chat.adopt_stored_choice()
    assert chat.config.model_name == "other:1b"


def test_an_unreadable_stored_choice_changes_nothing(app, client, settings):
    chat = app.state.services.assistant_chat
    before = chat.config.model_name
    path = _stored_choice(settings, "x", "not a time")
    chat.adopt_stored_choice()
    assert chat.config.model_name == before and path.exists()


def test_mentions_find_your_things_only(client, people, model):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    made = client.post("/api/watchlists", json={"name": "Tech names", "tickers": []}, headers=alice)
    assert made.status_code in (200, 201), made.text
    found = client.get(f"{API}/mentions?q=tech&kinds=watchlist", headers=alice).json()
    assert [(i["kind"], i["label"]) for i in found["items"]] == [("watchlist", "Tech names")]
    assert client.get(f"{API}/mentions?q=tech&kinds=watchlist", headers=bob).json()["items"] == []
    every = client.get(f"{API}/mentions?q=", headers=alice).json()
    assert set(every) == {"items", "skipped"}


def test_mentions_never_name_another_persons_private_universe(client, people, model):
    """A private universe (REQ-UNIV-SET-23) is its owner's alone, in the
    mention search too (REQ-QUAL-OPEN-18)."""
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    body = {"id": "u_bobs", "kind": "list", "name": "Bobs picks", "spec": {"tickers": ["UP.US"]}}
    made = client.post("/api/universes", json=body, headers=bob)
    assert made.status_code in (200, 201), made.text
    mine = client.get(f"{API}/mentions?q=picks&kinds=universe", headers=bob).json()
    assert [i["label"] for i in mine["items"]] == ["Bobs picks"]
    theirs = client.get(f"{API}/mentions?q=picks&kinds=universe", headers=alice).json()
    assert theirs["items"] == []


def test_the_purge_removes_old_deleted_chats_with_a_tombstone(app, client, people, model, settings):
    alice = people["alice"]["headers"]
    cid = _answered(app, client, alice, model)
    assert client.delete(f"{API}/conversations/{cid}", headers=alice).status_code in (200, 204)
    old = (datetime.now(UTC) - timedelta(days=30)).isoformat(timespec="seconds")
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE assistant_conversations SET deleted_at = ? WHERE id = ?", [old, cid])
    assert app.state.services.assistant_chat.purge() == 1
    with SqliteState(settings.state.path) as state:
        assert not state.sql("SELECT 1 FROM assistant_conversations WHERE id = ?", [cid])
        tomb = state.sql(
            "SELECT counts_json FROM assistant_purges WHERE conversation_id = ?", [cid]
        )
    assert json.loads(tomb[0]["counts_json"])["messages"] >= 2


def _file(state, file_id: str, owner: str, at: str) -> None:
    state.execute(
        "INSERT INTO assistant_attachments (id, owner_id, conversation_id, kind, name, mime,"
        " size_bytes, sha256, rel_path, created_at)"
        " VALUES (?, ?, NULL, 'text', 'a.txt', 'text/plain', 1, ?, ?, ?)",
        [file_id, owner, file_id, f"gone/{file_id}.txt", at],
    )


def test_the_purge_follows_the_retention_table(app, client, people, model, settings):
    """REQ-QUAL-PRIV-10: chats, unused files and reported answers go on time,
    and the retention table's check agrees before and after."""
    from stonks.retention import RetentionContext, retention_rules

    owner = people["alice"]["id"]
    alice = people["alice"]["headers"]
    old_chat, pinned, fresh = (_answered(app, client, alice, model) for _ in range(3))
    chat = app.state.services.assistant_chat
    chat.config.retention_days = 30
    settings.assistant.retention_days = 30
    old = (datetime.now(UTC) - timedelta(days=31)).isoformat(timespec="seconds")
    recent = datetime.now(UTC).isoformat(timespec="seconds")
    rule = next(r for r in retention_rules() if r.id == "assistant_chats")

    def due() -> int:
        with SqliteState(settings.state.path) as state:
            ctx = RetentionContext(
                settings=settings.retention,
                now=datetime.now(UTC),
                state=state,
                assistant=settings.assistant,
            )
            return rule.apply(ctx)["due"]

    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE assistant_conversations SET updated_at = ? WHERE id IN (?, ?)",
            [old, old_chat, pinned],
        )
        state.execute(
            "UPDATE assistant_conversations SET pinned_at = ? WHERE id = ?", [old, pinned]
        )
        _file(state, "att_unsent", owner, old)
        _file(state, "att_new", owner, recent)
        _file(state, "att_sent_old", owner, old)
        _file(state, "att_sent_fresh", owner, old)
        for cid, att in ((old_chat, "att_sent_old"), (fresh, "att_sent_fresh")):
            state.execute(
                "UPDATE assistant_messages SET attachments_json = ?"
                " WHERE conversation_id = ? AND role = 'user'",
                [json.dumps([att]), cid],
            )
        for case, status, at in (
            ("cas_old", "new", old),
            ("cas_promoted", "promoted", old),
            ("cas_new", "new", recent),
        ):
            state.execute(
                "INSERT INTO assistant_cases (id, user_id, frozen_json, status, created_at)"
                " VALUES (?, ?, '{}', ?, ?)",
                [case, owner, status, at],
            )
    assert due() == 3  # one chat, one unsent file, one reported answer
    assert chat.purge() == 1
    assert due() == 0
    with SqliteState(settings.state.path) as state:
        chats = {r["id"] for r in state.sql("SELECT id FROM assistant_conversations")}
        files = {r["id"] for r in state.sql("SELECT id FROM assistant_attachments")}
        cases = {r["id"] for r in state.sql("SELECT id FROM assistant_cases")}
    assert chats == {pinned, fresh}
    assert files == {"att_new", "att_sent_fresh"}
    assert cases == {"cas_promoted", "cas_new"}


def test_the_retention_table_shows_the_chat_days_in_use(settings):
    from stonks.app.data_rules import retention_table

    settings.assistant.retention_days = 45
    settings.assistant.deleted_retention_days = 3
    row = next(r for r in retention_table(settings) if r.rule == "assistant_chats")
    assert (
        row.keep.startswith("45 days after the last message") and "3 days in Recently" in row.keep
    )
    assert row.personal and "assistant_purge" in row.removed_by
    settings.assistant.retention_days = 0
    row = next(r for r in retention_table(settings) if r.rule == "assistant_chats")
    assert row.keep.startswith("no limit")
