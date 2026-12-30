"""Security review fixes of the agentic chat: attachments, video frames and
skill imports (design 6.4, 6.5; CHAT-ATT-*, CHAT-SKILL-*, never crash, never
stall). No network."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest
from PIL import Image, PngImagePlugin

from stonks.app.assistant_chat_more import ChatExtrasMixin
from stonks.app.assistant_views import ChatError
from stonks.assistant import guard
from stonks.assistant import skills as skills_mod
from stonks.assistant.attachments import AttachmentError, AttachmentStore
from stonks.assistant.chat_store import ChatStore
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.settings import AssistantEnvelope, AttachmentSettings
from stonks.auth.principal import Principal
from tests.unit.assistant.chat_support import OTHER, OWNER, config, harness, make_state, run


def _store(tmp_path: Path, **settings: Any) -> AttachmentStore:
    chat = ChatStore(make_state(tmp_path))
    return AttachmentStore(
        chat, AttachmentSettings(dir=tmp_path / "att", min_free_disk_mb=0, **settings), tmp_path
    )


def _image(fmt: str, w: int = 32, h: int = 24) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), (10, 120, 200)).save(out, format=fmt)
    return out.getvalue()


# ---- attachments ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "mime", "data"),
    [
        ("page.html", "text/html", b"<p>hi</p>"),
        ("x.txt", "image/svg+xml", b"just text"),
        ("logo.svg", "text/plain", b"<svg onload=alert(1)></svg>"),
        ("notes.txt", "text/plain", b"  <!DOCTYPE html><script>alert(1)</script>"),
        ("notes.txt", "text/plain", b"\xef\xbb\xbf<svg/onload=alert(1)>"),
    ],
)
def test_pages_svg_and_xml_are_refused(tmp_path, name, mime, data):
    store = _store(tmp_path)
    with pytest.raises(AttachmentError) as exc:
        store.add(OWNER, None, name, mime, data)
    assert exc.value.status == 415


def test_an_unknown_text_type_is_stored_and_served_as_plain_text(tmp_path):
    att = _store(tmp_path).add(OWNER, None, "a.txt", "text/x-anything", b"hello")
    assert att.kind == "text" and att.mime == "text/plain"


def test_another_persons_attachment_never_reaches_the_model_or_the_view(tmp_path):
    store = _store(tmp_path)
    mine = store.add(OWNER, None, "secret.txt", "text/plain", b"alice's notes")
    assert [a.id for a in store.many(OWNER, [mine.id])] == [mine.id]
    assert store.many(OTHER, [mine.id]) == []
    assert store.for_model(OTHER, [mine.id], vision=True) == ([], ())
    parts, _ = store.for_model(OWNER, [mine.id], vision=False)
    assert "alice's notes" in parts[0]


def test_video_frames_must_be_a_web_image_format(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(AttachmentError):
        store.add_video(OWNER, None, [_image("BMP")], {"durationSeconds": 2})
    ok = store.add_video(OWNER, None, [_image("JPEG")], {"durationSeconds": 2})
    assert ok.kind == "video"


def test_a_bad_duration_is_a_refusal_not_a_crash(tmp_path):
    with pytest.raises(AttachmentError):
        _store(tmp_path).add_video(OWNER, None, [_image("JPEG")], {"durationSeconds": "long"})


def test_an_oversized_image_is_refused_before_any_pixel_is_decoded(tmp_path, monkeypatch):
    def no_decode(self):  # pragma: no cover - must not run
        raise RuntimeError("decoded")

    monkeypatch.setattr(PngImagePlugin.PngImageFile, "load", no_decode)
    store = _store(tmp_path, max_image_side=256)
    with pytest.raises(AttachmentError, match="px on a side"):
        store.add(OWNER, None, "wide.png", "image/png", _image("PNG", 300, 10))


# ---- video frames are counted and capped before they are read ----------------------


class _Frame:
    def __init__(self, size: int = 1000) -> None:
        self.reads = 0
        self.size = size

    async def read(self, n: int = -1) -> bytes:
        self.reads += 1
        want = self.size if n < 0 else min(n, self.size)
        return b"\xff" * want


class _Host(ChatExtrasMixin):
    def __init__(self, **attachments: Any) -> None:
        self.config = config(attachments=AttachmentSettings(**attachments))


PRINCIPAL = Principal.service("test")


def test_too_many_video_frames_are_refused_without_reading_any():
    host = _Host(max_frames=8)
    frames = [_Frame() for _ in range(1000)]
    with pytest.raises(ChatError) as exc:
        anyio.run(host.upload_video, PRINCIPAL, frames, "{}", None)
    assert exc.value.http_status == 422
    assert all(f.reads == 0 for f in frames)


def test_video_frames_stop_reading_once_the_size_cap_is_passed():
    host = _Host(max_frames=8, max_file_bytes=1024)
    frames = [_Frame(size=1000) for _ in range(8)]
    with pytest.raises(ChatError) as exc:
        anyio.run(host.upload_video, PRINCIPAL, frames, "{}", None)
    assert exc.value.http_status == 413
    assert [f.reads for f in frames] == [1, 1, 0, 0, 0, 0, 0, 0]


def test_video_meta_must_be_an_object():
    host = _Host(max_frames=8)
    with pytest.raises(ChatError) as exc:
        anyio.run(host.upload_video, PRINCIPAL, [_Frame()], "[1, 2]", None)
    assert exc.value.http_status == 422


# ---- the envelope's write rate -------------------------------------------------------


def test_a_write_burst_is_refused_and_freezes_the_assistant(tmp_path):
    factory = make_state(tmp_path)
    store = ChatStore(factory)
    conv = store.create(OWNER)
    envelope = AssistantEnvelope(max_writes_per_minute=2, max_writes_per_hour=40)
    now = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
    check = guard.write_limiter(OWNER, envelope, clock=lambda: now)
    for i in (1, 2):
        assert store.reserve_write(OWNER, conv.id, f"c{i}", "x", check, now=now) is None
    refusal = store.reserve_write(OWNER, conv.id, "c3", "x", check, now=now)
    assert refusal is not None and "frozen" in refusal
    with factory() as state:
        assert guard.writes_since(state, OWNER, now - timedelta(minutes=1)) == 2
        assert guard.gate_for(state, OWNER, envelope, now=now).research_only
        # another person's writes are their own
        assert guard.writes_since(state, OTHER, now - timedelta(minutes=1)) == 0


def test_a_refused_write_never_reaches_the_tool(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("create_price_alert", {"ticker": "AAPL.US", "above": 200}),)),
            Script(text="Could not set it."),
        ]
    )
    seen: list[tuple[str, str]] = []

    def refuse(tool_call_id: str, tool: str) -> str | None:
        seen.append((tool_call_id, tool))
        return "Not run: more than 5 writes in a minute."

    h = harness(tmp_path, model, write_check=refuse)
    cid = h.conversation(categories=["alerts"])
    # the person said "don't ask again": an alert otherwise waits (CHAT-GENUI-15)
    h.store.allow_tool(cid, "create_price_alert")

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at AAPL.US")
            await h.runtime.wait(tid)

    run(go)
    assert h.bridge.calls == []
    assert [tool for _, tool in seen] == ["create_price_alert"]
    tools = [m for m in h.store.all_messages(cid) if m.role == "tool"]
    assert "more than 5 writes" in tools[0].content


def test_a_failing_write_check_fails_closed(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("create_price_alert", {"ticker": "AAPL.US"}),)),
            Script(text="ok"),
        ]
    )

    def broken(tool_call_id: str, tool: str) -> str | None:
        raise RuntimeError("database is locked")

    h = harness(tmp_path, model, write_check=broken)
    cid = h.conversation(categories=["alerts"])
    # the person said "don't ask again": an alert otherwise waits (CHAT-GENUI-15)
    h.store.allow_tool(cid, "create_price_alert")

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at AAPL.US")
            await h.runtime.wait(tid)

    run(go)
    assert h.bridge.calls == []
    tools = [m for m in h.store.all_messages(cid) if m.role == "tool"]
    assert "safety check failed" in tools[0].content


def test_reads_never_count_against_the_write_rate(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("get_portfolio", {"ticker": "x"}),)), Script(text="ok")]
    )
    seen: list[str] = []
    h = harness(tmp_path, model, write_check=lambda cid, tool: seen.append(tool))
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at $x T0 T1 T2 T3 T4 T5 T6")
            await h.runtime.wait(tid)

    run(go)
    assert seen == [] and h.bridge.calls == [("get_portfolio", {"ticker": "x"})]


# ---- skill imports -----------------------------------------------------------------


def test_a_skill_name_must_be_plain_text():
    text = "---\nname: [a, b]\ndescription: d\n---\nbody\n"
    with pytest.raises(skills_mod.SkillError):
        skills_mod.parse_markdown(text)


def test_a_yaml_alias_tree_in_a_skill_is_refused_not_expanded():
    text = (
        "---\n"
        'a: &a ["x","x","x","x","x","x","x","x","x","x"]\n'
        "b: &b [*a,*a,*a,*a,*a,*a,*a,*a,*a,*a]\n"
        "c: &c [*b,*b,*b,*b,*b,*b,*b,*b,*b,*b]\n"
        "name: *c\n"
        "description: *c\n"
        "allowed-tools: [*c]\n"
        "---\nbody\n"
    )
    with pytest.raises(skills_mod.SkillError):
        skills_mod.parse_markdown(text)


def test_allowed_tools_must_be_names():
    text = "---\nname: ok\ndescription: d\nallowed-tools: [[get_portfolio]]\n---\nbody\n"
    with pytest.raises(skills_mod.SkillError):
        skills_mod.parse_markdown(text)
