"""The AG-UI encoder against the golden fixtures (CHAT-STREAM-14).

The console replays the same ``wire`` lists in ``chat-state.spec.ts``.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, get_args

import pytest

from stonks.api.agui import heartbeat_frame, sse_frame, to_agui
from stonks.assistant.events import ChatEvent, ChatEventKind
from tests.unit.assistant.agui_cases import SINGLE, T0, THREAD, all_cases

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "assistant" / "agui"
REGEN = os.environ.get("STONKS_REGEN_AGUI") == "1"
CAMEL = re.compile(r"^[a-z][a-zA-Z0-9]*$")


def encode(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the event log stores: each wire event with its seq and time."""
    out: list[dict[str, Any]] = []
    for e in events:
        chat = ChatEvent(e["kind"], e["data"], run_id=e["runId"])
        for wire in to_agui(chat, THREAD):
            seq = len(out) + 1
            out.append({**wire, "seq": seq, "timestamp": T0 + seq * 10})
    return out


@pytest.mark.parametrize("name", sorted(all_cases()))
def test_chat_stream_14_encoder_matches_golden_fixture(name: str) -> None:
    cases = all_cases()[name]
    wire = encode(cases)
    path = FIXTURES / f"{name}.json"
    if REGEN:
        FIXTURES.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {"name": name, "threadId": THREAD, "input": cases, "wire": wire},
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
    golden = json.loads(path.read_text(encoding="utf-8"))
    assert golden["input"] == cases
    assert golden["wire"] == wire


def test_chat_stream_14_every_event_kind_has_a_fixture() -> None:
    covered = {e["kind"] for events in all_cases().values() for e in events}
    kinds = set(get_args(ChatEventKind)) - {"heartbeat"}  # heartbeat has no seq
    assert kinds <= covered, kinds - covered


def _keys(node: Any, *, top: bool = True) -> list[str]:
    if not isinstance(node, dict):
        return []
    out: list[str] = []
    for key, value in node.items():
        out.append(key)
        # widget data and tool arguments are free-form payloads
        if key in ("data", "args", "arguments", "query") and not top:
            continue
        if isinstance(value, dict):
            out.extend(_keys(value, top=False))
        elif isinstance(value, list):
            for item in value:
                out.extend(_keys(item, top=False))
    return out


def test_chat_stream_14_wire_keys_are_camel_case() -> None:
    for name, events in all_cases().items():
        for wire in encode(events):
            bad = [k for k in _keys(wire) if not CAMEL.match(k)]
            assert not bad, (name, bad)


def test_chat_stream_14_tool_args_go_in_one_delta_and_run_id_rides_along() -> None:
    wire = encode(SINGLE["tool_call"])
    assert [w["type"] for w in wire] == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END"]
    assert json.loads(wire[1]["delta"]) == {"portfolio_id": "pf_default"}
    assert all(w["runId"] == "trn_00112233aabbccdd" for w in wire)
    # conversation-level events carry no run
    assert "runId" not in encode(SINGLE["queue"])[0]


def test_chat_stream_14_sse_frame_has_id_and_no_event_field() -> None:
    wire = encode(SINGLE["done"])[0]
    frame = sse_frame(wire)
    assert frame.startswith("id: 1\ndata: {")
    assert "event:" not in frame
    assert frame.endswith("\n\n")
    assert json.loads(frame.split("data: ", 1)[1]) == wire


def test_chat_stream_14_heartbeat_has_no_id() -> None:
    frame = heartbeat_frame(T0)
    assert not frame.startswith("id:")
    body = json.loads(frame[len("data: ") :])
    assert body["name"] == "stonks.heartbeat" and "seq" not in body


def test_chat_stream_14_legacy_encoder_unchanged() -> None:
    from stonks.app.assistant import event_view
    from stonks.assistant.loop import AssistantEvent

    view = event_view(AssistantEvent("text", {"delta": "hi"}))
    assert view.model_dump() == {"kind": "text", "data": {"delta": "hi"}}
