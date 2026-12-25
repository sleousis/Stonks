"""Read-only share links for one chat (CHAT-LIST-9, CHAT-PRIV-12).

A link opens only for people signed in to this Stonks, any role from viewer
up. It shows the chat as it was when the link was made, with account numbers
and IBANs masked and the raw tool data hidden unless the owner included it.
Deleting the chat, stopping the share or making a new link closes the old one.
"""

from __future__ import annotations

from stonks.assistant.model import ToolCall
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_assistant_chat_api import API, _chat

SHARED = "/api/assistant/shared"
ACCOUNT = "DU1234567"
IBAN = "GB33BUKB20201555555555"


def _seed(app, cid: str) -> None:
    """A question, a tool call with its result and an answer on the active path."""
    store = app.state.services.assistant_chat.store
    q = store.add_message(cid, "user", f"Why did account {ACCOUNT} drop?", parent_id=None)
    call = ToolCall(id="call-1", name="get_positions", arguments={"account": ACCOUNT})
    a1 = store.add_message(cid, "assistant", "", parent_id=q, tool_calls=[call])
    t = store.add_message(
        cid,
        "tool",
        f'{{"account": "{ACCOUNT}", "iban": "{IBAN}"}}',
        parent_id=a1,
        tool_call_id="call-1",
        tool_name="get_positions",
    )
    store.add_message(cid, "assistant", f"Account {ACCOUNT} fell 2% on AAPL.", parent_id=t)


def _share(client, headers, cid: str, **body) -> dict:
    resp = client.post(f"{API}/{cid}/share", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_a_viewer_reads_a_shared_chat_masked_with_tool_data_hidden(app, client, people):
    alice, vic = people["alice"]["headers"], people["vic"]["headers"]
    cid = _chat(client, alice)
    _seed(app, cid)
    made = _share(client, alice, cid)
    assert made["path"] == f"/assistant/shared/{made['token']}"
    assert made["showToolData"] is False

    resp = client.get(f"{SHARED}/{made['token']}", headers=vic)
    assert resp.status_code == 200, resp.text
    view = resp.json()
    assert view["showToolData"] is False
    roles = [m["role"] for m in view["messages"]]
    assert roles == ["user", "assistant", "assistant"]
    text = resp.text
    assert ACCOUNT not in text and IBAN not in text
    assert "*****4567" in view["messages"][0]["content"]
    # tool names only: no arguments and no results
    assert view["messages"][1]["toolCalls"] == [{"name": "get_positions", "arguments": None}]
    assert "iban" not in text


def test_the_owner_can_include_tool_data_which_is_still_masked(app, client, people):
    alice, vic = people["alice"]["headers"], people["vic"]["headers"]
    cid = _chat(client, alice)
    _seed(app, cid)
    made = _share(client, alice, cid, showToolData=True)
    view = client.get(f"{SHARED}/{made['token']}", headers=vic).json()
    assert view["showToolData"] is True
    assert [m["role"] for m in view["messages"]] == ["user", "assistant", "tool", "assistant"]
    call = view["messages"][1]["toolCalls"][0]
    assert call["name"] == "get_positions" and call["arguments"] == {"account": "*****4567"}
    assert view["messages"][2]["toolName"] == "get_positions"
    assert ACCOUNT not in str(view) and IBAN not in str(view)


def test_the_link_shows_the_chat_as_it_was_when_shared(app, client, people):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    cid = _chat(client, alice)
    _seed(app, cid)
    token = _share(client, alice, cid)["token"]
    store = app.state.services.assistant_chat.store
    conv = store.conversation(cid)
    assert conv is not None
    store.add_message(cid, "user", "a later private question", parent_id=conv.active_leaf_id)
    text = client.get(f"{SHARED}/{token}", headers=bob).text
    assert "later private question" not in text


def test_a_link_needs_sign_in_and_a_wrong_token_is_not_found(app, client, people):
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    _seed(app, cid)
    token = _share(client, alice, cid)["token"]
    assert client.get(f"{SHARED}/{token}").status_code == 401
    assert client.get(f"{SHARED}/not-a-real-token", headers=alice).status_code == 404


def test_only_the_owner_shares_and_sees_the_share(app, client, people):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    cid = _chat(client, alice)
    _seed(app, cid)
    assert client.post(f"{API}/{cid}/share", json={}, headers=bob).status_code == 404
    assert client.get(f"{API}/{cid}/share", headers=alice).json() is None
    _share(client, alice, cid)
    state = client.get(f"{API}/{cid}/share", headers=alice).json()
    assert state["showToolData"] is False and state["createdAt"]
    assert "token" not in state
    assert client.get(f"{API}/{cid}/share", headers=bob).status_code == 404
    assert client.delete(f"{API}/{cid}/share", headers=bob).status_code == 404


def test_stopping_a_share_or_making_a_new_link_closes_the_old_one(app, client, people):
    alice, vic = people["alice"]["headers"], people["vic"]["headers"]
    cid = _chat(client, alice)
    _seed(app, cid)
    old = _share(client, alice, cid)["token"]
    new = _share(client, alice, cid)["token"]
    assert old != new
    assert client.get(f"{SHARED}/{old}", headers=vic).status_code == 404
    assert client.get(f"{SHARED}/{new}", headers=vic).status_code == 200
    assert client.delete(f"{API}/{cid}/share", headers=alice).status_code == 204
    assert client.get(f"{SHARED}/{new}", headers=vic).status_code == 404
    assert client.get(f"{API}/{cid}/share", headers=alice).json() is None


def test_deleting_the_chat_closes_its_link_and_a_purge_removes_it(app, client, people, settings):
    alice, vic = people["alice"]["headers"], people["vic"]["headers"]
    cid = _chat(client, alice)
    _seed(app, cid)
    token = _share(client, alice, cid)["token"]
    assert client.delete(f"{API}/{cid}", headers=alice).status_code == 204
    assert client.get(f"{SHARED}/{token}", headers=vic).status_code == 404
    assert client.post(f"{API}/{cid}/restore", headers=alice).status_code == 200
    assert client.get(f"{SHARED}/{token}", headers=vic).status_code == 200
    assert client.delete(f"{API}/{cid}", headers=alice).status_code == 204
    assert client.post(f"{API}/{cid}/purge", headers=alice).status_code == 204
    with SqliteState(settings.state.path) as state:
        left = state.sql("SELECT COUNT(*) FROM assistant_chat_shares")[0][0]
    assert left == 0


def test_an_empty_chat_cannot_be_shared(client, people):
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    resp = client.post(f"{API}/{cid}/share", json={}, headers=alice)
    assert resp.status_code == 409
    assert resp.json()["code"] == "empty_chat"


def test_a_temporary_chat_cannot_be_shared(app, client, people, settings):
    """It is not kept, so no copy of it may stay behind a link (CHAT-PRIV-9)."""
    alice = people["alice"]["headers"]
    cid = _chat(client, alice, temporary=True)
    _seed(app, cid)
    resp = client.post(f"{API}/{cid}/share", json={}, headers=alice)
    assert resp.status_code == 409
    assert resp.json()["code"] == "temporary"
    with SqliteState(settings.state.path) as state:
        assert not state.sql("SELECT 1 FROM assistant_chat_shares")


def test_the_link_is_never_kept_for_a_repeated_request(app, client, people, settings):
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    _seed(app, cid)
    keyed = {**alice, "Idempotency-Key": "share-key-0001"}
    first = client.post(f"{API}/{cid}/share", json={}, headers=keyed)
    assert first.status_code == 201, first.text
    assert first.headers["Cache-Control"] == "no-store"
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT body FROM idempotency_keys WHERE key = 'share-key-0001'")
    assert [bytes(r["body"] or b"") for r in rows] == [b""]
    again = client.post(f"{API}/{cid}/share", json={}, headers=keyed)
    assert again.status_code == 409 and first.json()["token"] not in again.text


def test_a_disabled_owner_closes_the_link(app, client, people, settings):
    alice, vic = people["alice"], people["vic"]["headers"]
    cid = _chat(client, alice["headers"])
    _seed(app, cid)
    token = _share(client, alice["headers"], cid)["token"]
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [alice["id"]])
    assert client.get(f"{SHARED}/{token}", headers=vic).status_code == 404


def test_sharing_and_stopping_write_audit_rows_without_the_token(app, client, people, settings):
    alice = people["alice"]["headers"]
    cid = _chat(client, alice)
    _seed(app, cid)
    token = _share(client, alice, cid, showToolData=True)["token"]
    assert client.delete(f"{API}/{cid}/share", headers=alice).status_code == 204
    # Stopping again changes nothing, so it adds no row.
    assert client.delete(f"{API}/{cid}/share", headers=alice).status_code == 204
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT action, target_kind, details_json FROM audit_log"
            " WHERE target_id = ? ORDER BY id",
            [cid],
        )
    assert [r["action"] for r in rows] == ["assistant.share", "assistant.unshare"]
    assert {r["target_kind"] for r in rows} == {"assistant_conversation"}
    assert rows[0]["details_json"] == '{"tool_data": true}'
    assert token not in str([tuple(r) for r in rows])
