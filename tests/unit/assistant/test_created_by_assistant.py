"""Objects the assistant creates remember the chat they came from (CHAT-TOOL-10).

A price alert, a strategy draft, a job or a watchlist made by a chat tool
gets one provenance row, so its home page can say "Created by assistant"
and link back. Only the owner's own chats are named, and a chat in
Recently deleted is not linked.
"""

from __future__ import annotations

from stonks.assistant import catalog
from stonks.assistant.fake import FakeChatModel, Script, call

from .chat_support import OTHER, OWNER, harness, run


def _go(h, cid, text: str = "hello") -> None:
    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, text)
            await h.runtime.wait(tid)

    run(go)


def test_each_creating_write_names_the_object_it_made():
    assert catalog.created_object("create_price_alert", {"id": "alr_1"}) == ("price_alert", "alr_1")
    assert catalog.created_object("create_draft", {"id": "d1"}) == ("strategy_draft", "d1")
    for name in ("run_backtest", "run_lab", "run_sweep", "run_signal_ic"):
        assert catalog.created_object(name, {"id": "job_1"}) == ("job", "job_1")
    assert catalog.created_object("create_watchlist", {"id": "wl_1"}) == ("watchlist", "wl_1")
    confirmed = {"applied": True, "job": {"id": "job_2"}}
    assert catalog.created_object("run_lab", confirmed) == ("job", "job_2")
    assert catalog.created_object("run_lab", {"preview": True, "budget": 20}) is None


def test_a_change_that_creates_nothing_or_names_no_id_records_nothing():
    assert catalog.created_object("update_price_alert", {"id": "alr_1"}) is None
    assert catalog.created_object("get_bars", {"id": "x"}) is None
    assert catalog.created_object("create_price_alert", {}) is None
    assert catalog.created_object("create_price_alert", "text") is None
    assert catalog.created_object("create_price_alert", {"id": 5}) is None


def test_every_created_kind_is_a_known_kind():
    assert set(catalog.CREATED_KINDS) == {"price_alert", "strategy_draft", "job", "watchlist"}


def test_a_chat_that_creates_an_alert_records_where_it_came_from(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("create_price_alert", {"ticker": "A"}, id="w1"),)),
            Script(text="Done."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["alerts"])
    h.store.allow_tool(cid, "create_price_alert")
    h.store.update(cid, title="Alerts for Apple")
    _go(h, cid, text="look at $A")
    rows = h.store.created_objects(OWNER, "price_alert")
    assert [(r.object_id, r.conversation_id, r.title) for r in rows] == [
        ("alr_1", cid, "Alerts for Apple")
    ]
    assert rows[0].tool_call_id == "w1"


def test_another_person_never_sees_the_link(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("create_price_alert", {"ticker": "A"}, id="w1"),)),
            Script(text="Done."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["alerts"])
    h.store.allow_tool(cid, "create_price_alert")
    _go(h, cid, text="look at $A")
    assert [r.object_id for r in h.store.created_objects(OWNER, "price_alert")] == ["alr_1"]
    assert h.store.created_objects(OTHER, "price_alert") == []
    assert h.store.created_objects(OWNER, "job") == []


def test_a_deleted_chat_is_not_linked(tmp_path):
    h = harness(tmp_path, FakeChatModel(turns=[]))
    cid = h.conversation()
    h.store.record_created(
        user_id=OWNER, conversation_id=cid, tool_call_id="w1", kind="job", object_id="job_1"
    )
    assert [r.object_id for r in h.store.created_objects(OWNER, "job")] == ["job_1"]
    h.store.update(cid, deleted_at="2026-12-19T10:00:00+00:00")
    assert h.store.created_objects(OWNER, "job") == []


def test_recording_the_same_object_twice_keeps_the_first(tmp_path):
    h = harness(tmp_path, FakeChatModel(turns=[]))
    first, second = h.conversation(), h.conversation()
    for cid, tc in ((first, "a"), (second, "b")):
        h.store.record_created(
            user_id=OWNER, conversation_id=cid, tool_call_id=tc, kind="job", object_id="job_1"
        )
    rows = h.store.created_objects(OWNER, "job")
    assert [(r.conversation_id, r.tool_call_id) for r in rows] == [(first, "a")]


def test_only_the_newest_objects_are_listed(tmp_path):
    h = harness(tmp_path, FakeChatModel(turns=[]))
    cid = h.conversation()
    for n in range(3):
        h.store.record_created(
            user_id=OWNER, conversation_id=cid, tool_call_id=f"t{n}", kind="job", object_id=f"j{n}"
        )
        with h.store._open() as state:
            state.execute(
                "UPDATE assistant_created_objects SET created_at = ? WHERE object_id = ?",
                [f"2026-12-1{n}T00:00:00+00:00", f"j{n}"],
            )
    assert [r.object_id for r in h.store.created_objects(OWNER, "job", limit=2)] == ["j2", "j1"]
