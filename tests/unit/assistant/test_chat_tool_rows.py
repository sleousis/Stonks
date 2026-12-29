"""Tools and agent steps, second lane (CHAT-TOOL-17, 19, 20, 21, 22).

A scripted model and a fake bridge: no network.
"""

from __future__ import annotations

import json
from typing import Any

from stonks.assistant import listings
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.runtime.runner import TurnPlan
from stonks.assistant.tools import ToolInfo, friendly_error

from .chat_support import OWNER, FakeBridge, harness, run, until

SHELL = {
    "items": [
        {"id": "SHEL.LSE", "name": "Shell plc", "exchange": "LSE", "currency": "GBX"},
        {"id": "SHEL.US", "name": "Shell plc ADR", "exchange": "NYSE", "currency": "USD"},
        {"id": "R6C0.XETRA", "name": "Shell plc", "exchange": "XETRA", "currency": "EUR"},
        {"id": "SHELL.US", "name": "Shell Midstream", "exchange": "NYSE", "currency": "USD"},
    ]
}
SEARCH = {"type": "object", "properties": {"q": {"type": "string"}}}
JOB = {"type": "object", "properties": {"job_id": {"type": "string"}}}


class LabBridge(FakeBridge):
    """The fake bridge with a resolver, the job tools and a lab run."""

    async def tools(self) -> list[ToolInfo]:
        return [
            *await super().tools(),
            ToolInfo("search_instruments", "find", SEARCH, True, False, False),
            ToolInfo("wait_for_job", "wait", JOB, True, False, False),
            ToolInfo("cancel_job", "cancel", JOB, False, True, False),
        ]


def _metas(h, cid: str) -> list[dict[str, Any]]:
    return [w["value"] for w in h.wire(cid) if w.get("name") == "stonks.tool_meta"]


def _tool_rows(h, cid: str) -> list[dict[str, Any]]:
    return [json.loads(m.content) for m in h.store.all_messages(cid) if m.role == "tool"]


def _grounding(h, cid: str) -> dict[str, Any]:
    return [w["value"] for w in h.wire(cid) if w.get("name") == "stonks.grounding"][-1]


def _resume(h, cid: str, tid: str, resume: dict[str, Any]) -> str:
    conv = h.store.conversation(cid)
    t2 = h.store.start_turn(
        cid,
        OWNER,
        kind="resume",
        user_message_id=None,
        model="f",
        prompt_version="t",
        thinking=False,
        parent_turn_id=tid,
    )
    h.runtime.launch(
        TurnPlan(
            cid,
            OWNER,
            t2,
            "resume",
            None,
            conv.active_leaf_id,
            parent_turn_id=tid,
            extra={"resume": resume},
        )
    )
    return t2


# ---- CHAT-TOOL-17: what could not be checked ---------------------------------------------


def test_chat_tool_17_a_timed_out_tool_is_named_in_words_and_never_verifies_a_figure(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("get_bars", {"ticker": "AAPL.US"}, id="b1"),)),
            Script(text="AAPL closed at 187.25."),
        ]
    )
    h = harness(tmp_path, model, bridge=FakeBridge(delay=5), tool_timeout_seconds=0.2)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at AAPL.US")
            await h.runtime.wait(tid)

    run(go)
    (row,) = _tool_rows(h, cid)
    # the model is told to say so first and not to present the rest as complete
    assert row["ok"] is False and "could not be checked" in row["hint"]
    g = _grounding(h, cid)
    assert {"what": "Read prices", "reason": "timed out"} in g["notChecked"]
    assert all(f["status"] != "verified" for f in g["figures"])


def test_chat_tool_17_a_retry_that_worked_takes_the_line_back(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("get_portfolio", id="p1"),)),
            Script(calls=(call("get_portfolio", {"ticker": "x"}, id="p2"),)),
            Script(text="Cash 1000."),
        ]
    )
    bridge = FakeBridge()
    h = harness(tmp_path, model, bridge=bridge)
    cid = h.conversation()
    first = [True]
    real_call = bridge.call

    async def flaky(name, arguments, progress=None):
        if first[0]:
            first[0] = False
            bridge.calls.append((name, dict(arguments)))
            from stonks.assistant.tools import ToolOutcome

            return ToolOutcome(ok=False, error="the tool failed (RuntimeError)")
        return await real_call(name, arguments, progress)

    bridge.call = flaky  # type: ignore[method-assign]

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at $x")
            await h.runtime.wait(tid)

    run(go)
    assert _grounding(h, cid)["notChecked"] == []


def test_chat_tool_17_a_declined_card_is_not_checked(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("engage_kill_switch", {"reason": "x"}, id="k1"),)),
            Script(text="Nothing was stopped."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["risk"])

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)
            (card,) = h.store.open_interrupts(cid)
            h.store.answer_interrupt(card.id, "cancelled", {"decision": "decline"})
            t2 = _resume(
                h,
                cid,
                tid,
                {
                    "kind": "confirm",
                    "toolCallId": card.tool_call_id,
                    "tool": card.payload["tool"],
                    "arguments": card.payload["arguments"],
                    "decision": "decline",
                },
            )
            await h.runtime.wait(t2)

    run(go)
    declined = _tool_rows(h, cid)[0]
    assert declined["ok"] is False and "could not be checked" in declined["hint"]
    assert {"what": "Stop trading", "reason": "declined"} in _grounding(h, cid)["notChecked"]


# ---- CHAT-TOOL-19: a full lab queue ---------------------------------------------------------


def test_chat_tool_19_a_full_lab_queue_reads_queued_behind_n_jobs():
    raw = (
        "Error executing tool run_lab: Too Many Requests (429): you already have 12 lab jobs"
        " waiting or running, the most one person may have (2 running and 10 waiting). Wait"
        " for one to finish, or cancel one, then start this again."
    )
    text = friendly_error(raw)
    assert text.startswith("Queued behind 12 jobs, so this was not started.")
    assert "429" not in text and "run_lab" not in text
    heavy = friendly_error(
        "Too Many Requests (429): you already have 3 data or export jobs waiting or running,"
        " and one person may have 3. Wait for one to finish, or cancel one, then start this again."
    )
    assert heavy.startswith("Queued behind 3 jobs, so this was not started.")


# ---- CHAT-TOOL-20: Stop never cancels a running job ----------------------------------------


def test_chat_tool_20_stopping_the_turn_leaves_the_running_job_alone(tmp_path):
    model = FakeChatModel(turns=[Script(calls=(call("wait_for_job", {"job_id": "j1"}, id="w"),))])
    bridge = LabBridge(delay=10)
    h = harness(tmp_path, model, bridge=bridge)
    cid = h.conversation(categories=["lab"])

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await until(lambda: bridge.calls)  # waiting on the job now
            await h.runtime.stop(tid)

    run(go)
    assert [name for name, _ in bridge.calls] == ["wait_for_job"]
    assert h.store.open_interrupts(cid) == []


# ---- CHAT-TOOL-21: several listings ---------------------------------------------------------


def test_chat_tool_21_listings_of_one_company_are_grouped():
    items = listings.listings_in(SHELL)
    ids = [g["id"] for g in listings.group_of("SHEL.US", items)]
    assert ids == ["SHEL.LSE", "SHEL.US", "R6C0.XETRA"]  # Shell Midstream is another company
    assert [g["id"] for g in listings.group_of("SHELL.US", items)] == ["SHELL.US"]
    classes = [
        {"id": "GOOGL.US", "name": "Alphabet Inc Class A"},
        {"id": "GOOG.US", "name": "Alphabet Inc Class C"},
    ]
    assert len(listings.group_of("GOOG.US", classes)) == 2
    assert listings.chosen_in(["I mean shel.lse please"]) == {"SHEL.LSE"}


def _listing_turn(tmp_path, scripts, user_text="draft an alert on Shell"):
    bridge = LabBridge()
    bridge.content["search_instruments"] = SHELL
    h = harness(tmp_path, FakeChatModel(turns=scripts), bridge=bridge)
    cid = h.conversation(categories=["alerts"])
    h.store.allow_tool(cid, "create_price_alert")
    return h, cid, bridge, user_text


def test_chat_tool_21_a_call_naming_one_of_several_listings_asks_with_chips(tmp_path):
    h, cid, bridge, text = _listing_turn(
        tmp_path,
        [
            Script(calls=(call("search_instruments", {"q": "Shell"}, id="s1"),)),
            Script(
                calls=(call("create_price_alert", {"ticker": "SHEL.US", "above": 30}, id="a1"),)
            ),
            Script(text="Alert set on the London listing."),
            # a later turn: the pick holds, nothing asks again
            Script(calls=(call("get_bars", {"ticker": "SHEL.LSE"}, id="b2"),)),
            Script(text="Prices read."),
        ],
    )

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, text)
            await h.runtime.wait(tid)
            (card,) = h.store.open_interrupts(cid)
            assert card.kind == "question"
            assert [c["id"] for c in card.payload["choices"]] == [
                "SHEL.LSE",
                "SHEL.US",
                "R6C0.XETRA",
            ]
            assert "Shell plc" in card.payload["prompt"]
            assert [n for n, _ in bridge.calls] == ["search_instruments"]  # nothing picked
            h.store.answer_interrupt(card.id, "answered", {"decision": "accept"})
            t2 = _resume(
                h,
                cid,
                tid,
                {
                    "kind": "question",
                    "toolCallId": card.tool_call_id,
                    "tool": "ask_user",
                    "arguments": {},
                    "decision": "accept",
                    "answer": {"choice": "SHEL.LSE"},
                    "listing": card.payload["listing"],
                    "choices": card.payload["choices"],
                },
            )
            await h.runtime.wait(t2)
            assert bridge.calls[-1] == ("create_price_alert", {"ticker": "SHEL.LSE", "above": 30})
            rows = _tool_rows(h, cid)
            assert rows[-1]["ok"] is True and rows[-1]["chosenListings"] == ["SHEL.LSE"]
            t3, _ = h.start(cid, "and its prices")
            await h.runtime.wait(t3)

    run(go)
    assert h.store.open_interrupts(cid) == []
    assert bridge.calls[-1] == ("get_bars", {"ticker": "SHEL.LSE"})


def test_chat_tool_21_a_listing_the_person_named_runs_at_once(tmp_path):
    h, cid, bridge, _text = _listing_turn(
        tmp_path,
        [
            Script(calls=(call("search_instruments", {"q": "Shell"}, id="s1"),)),
            Script(calls=(call("create_price_alert", {"ticker": "SHEL.LSE"}, id="a1"),)),
            Script(text="Done."),
        ],
    )

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "an alert on SHEL.LSE")
            await h.runtime.wait(tid)

    run(go)
    assert h.store.open_interrupts(cid) == []
    assert bridge.calls[-1][0] == "create_price_alert"


def test_chat_tool_21_declining_the_listing_question_runs_nothing(tmp_path):
    h, cid, bridge, text = _listing_turn(
        tmp_path,
        [
            Script(calls=(call("search_instruments", {"q": "Shell"}, id="s1"),)),
            Script(calls=(call("get_bars", {"ticker": "R6C0.XETRA"}, id="b1"),)),
            Script(text="I did not read prices."),
        ],
    )

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, text)
            await h.runtime.wait(tid)
            (card,) = h.store.open_interrupts(cid)
            h.store.answer_interrupt(card.id, "cancelled", {"decision": "decline"})
            t2 = _resume(
                h,
                cid,
                tid,
                {
                    "kind": "question",
                    "toolCallId": card.tool_call_id,
                    "tool": "ask_user",
                    "arguments": {},
                    "decision": "decline",
                    "listing": card.payload["listing"],
                },
            )
            await h.runtime.wait(t2)

    run(go)
    assert [n for n, _ in bridge.calls] == ["search_instruments"]
    assert {"what": "Read prices", "reason": "declined"} in _grounding(h, cid)["notChecked"]
