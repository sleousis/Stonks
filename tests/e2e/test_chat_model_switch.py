"""Model switching and Thinking in the chat, end to end (CHAT-MODEL-37,
CHAT-THINK-13): the picker, each switch phase and every failure path.

The stack's assistant is a fake chat model with no GPU, so the shared model
slot is served by :class:`FakeSlot`, a scripted model server in front of the
page's model routes (``/api/assistant/model*``). Each scenario plays one
switch: a normal load, a load that hangs, a load that fails and falls back
to the default, the model server down, and a pick during a streaming answer.

``STONKS_E2E_SHOTS=<folder>`` saves a screenshot of every state there.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.conftest import Visit
from tests.e2e.test_chat_core import send
from tests.e2e.test_chat_shell import chat_person, open_assistant

pytestmark = pytest.mark.e2e

SHOTS = Path(os.environ["STONKS_E2E_SHOTS"]) if os.environ.get("STONKS_E2E_SHOTS") else None

GEMMA = {
    "id": "gemma",
    "label": "Gemma 4 12B",
    "model": "gemma4:12b-it-q4_K_M",
    "hint": "Quickest to answer and best at reading charts",
    "supports_thinking": True,
    "supports_vision": True,
    "research": True,
    "thinking_first_answer_seconds": 3.0,
}
QWEN = {
    "id": "qwen",
    "label": "Qwen3.5 9B",
    "model": "qwen3.5:9b-q4_K_M",
    "hint": "Lighter on the GPU and writes faster once it starts",
    "supports_thinking": True,
    "supports_vision": True,
    "research": False,
    "thinking_first_answer_seconds": 25.0,
}
MODELS = {"gemma": GEMMA, "qwen": QWEN}


def _iso(t: float | None) -> str | None:
    return None if t is None else datetime.fromtimestamp(t, UTC).isoformat()


class FakeSlot:
    """A scripted model slot. ``plan`` is a list of ``(phase, seconds)`` the
    switch walks through; the last phase is where it ends (ready, failed...).
    ``hang`` keeps it loading until cancelled; ``slow_after`` sets the slow
    flag (CHAT-MODEL-5)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.loaded: str | None = "gemma"
        self.switches: list[dict[str, Any]] = []
        self.picks: list[str] = []
        self.scenario = "normal"
        self.estimate: float | None = 9.0

    # ---- switch records -------------------------------------------------------

    def _new(self, to: str, *, reason: str = "pick", mine: bool = True) -> dict[str, Any]:
        now = time.time()
        rec = {
            "id": f"msw_{len(self.switches) + 1}",
            "reason": reason,
            "mine": mine,
            "from": self.loaded,
            "to": to,
            "start": now,
            "plan": self._plan(to, reason),
            "cancelled_at": None,
            "notice": None,
        }
        self.switches.append(rec)
        return rec

    def _plan(self, to: str, reason: str) -> list[tuple[str, float, dict[str, Any]]]:
        s = self.scenario
        if reason == "fallback":
            return [("loading", 2.0, {}), ("warming", 0.6, {}), ("ready", 0, {})]
        if s == "hang":
            return [("unloading", 0.8, {}), ("loading", 1e9, {"slow_after": 3.0})]
        if s == "fail":
            return [
                ("unloading", 0.8, {}),
                ("loading", 2.0, {}),
                (
                    "failed",
                    0,
                    {
                        "code": "load_rejected",
                        "error": f"{MODELS[to]['label']} could not load. "
                        "The model file may be damaged",
                    },
                ),
            ]
        if s == "down":
            return [
                (
                    "failed",
                    0,
                    {
                        "code": "unreachable",
                        "error": "The model server is not answering. Retrying in 15 s",
                        "retry_in": 15,
                    },
                )
            ]
        if s == "low_memory":
            label = MODELS[to]["label"]
            return [
                (
                    "failed",
                    0,
                    {
                        "code": "low_memory",
                        "error": f"Not enough free memory on the server to load {label}. "
                        "Try again in a few minutes",
                    },
                )
            ]
        if s == "waiting":
            return [
                ("waiting", 4.0, {"queue": 1, "wait": 40}),
                ("unloading", 0.8, {}),
                ("loading", 3.0, {}),
                ("warming", 0.8, {}),
                ("ready", 0, {}),
            ]
        if s == "partial":
            return [
                ("unloading", 0.5, {}),
                ("loading", 1.5, {}),
                ("warming", 0.5, {}),
                ("ready", 0, {"placement": "partial"}),
            ]
        return [
            ("unloading", 1.2, {}),
            ("loading", 4.0, {}),
            ("warming", 1.2, {}),
            ("ready", 0, {}),
        ]

    def _state(self, rec: dict[str, Any], now: float) -> dict[str, Any]:
        """Where ``rec`` is at ``now``: its status, phase starts and extras."""
        t = rec["start"]
        phases: dict[str, str | None] = {}
        for i, (phase, secs, extra) in enumerate(rec["plan"]):
            phases[phase] = _iso(t)
            last = i == len(rec["plan"]) - 1
            if rec["cancelled_at"] is not None and rec["cancelled_at"] < t + secs:
                return {
                    "status": "cancelled",
                    "phases": phases,
                    "phase_at": rec["cancelled_at"],
                    "finished": rec["cancelled_at"],
                    "extra": {"code": "cancelled"},
                }
            if last or now < t + secs:
                done = phase in ("ready", "failed", "cancelled", "interrupted")
                return {
                    "status": phase,
                    "phases": phases,
                    "phase_at": t,
                    "finished": t if done else None,
                    "extra": extra,
                }
            t += secs
        raise AssertionError("unreachable")

    def view(self, rec: dict[str, Any], now: float | None = None) -> dict[str, Any]:
        now = now or time.time()
        st = self._state(rec, now)
        extra = st["extra"]
        status = st["status"]
        if status == "ready" and rec["reason"] != "warm":
            with self.lock:
                self.loaded = rec["to"]
        if status == "unloading":
            with self.lock:
                self.loaded = None
        load_from = st["phases"].get("loading")
        slow_after = extra.get("slow_after")
        load_start = datetime.fromisoformat(load_from).timestamp() if load_from else None
        slow = bool(
            status == "loading"
            and slow_after is not None
            and load_start is not None
            and now - load_start > slow_after
        )
        retry_in = extra.get("retry_in")
        return {
            "id": rec["id"],
            "reason": rec["reason"],
            "mine": rec["mine"],
            "from_model": rec["from"],
            "from_label": MODELS[rec["from"]]["label"] if rec["from"] else None,
            "to_model": rec["to"],
            "to_label": MODELS[rec["to"]]["label"],
            "status": status,
            "phases": {k: v for k, v in st["phases"].items() if v},
            "phase_started_at": _iso(st["phase_at"]),
            "created_at": _iso(rec["start"]),
            "finished_at": _iso(st["finished"]),
            "elapsed_seconds": round(now - rec["start"], 1),
            "load_elapsed_seconds": None,
            "load_seconds": None,
            "estimate_seconds": self.estimate,
            "first_loads": self.estimate is None,
            "slow": slow,
            "queue_position": extra.get("queue"),
            "wait_seconds": extra.get("wait"),
            "waiting_for_other_chat": status == "waiting",
            "placement": extra.get("placement", "gpu") if status == "ready" else None,
            "error_code": extra.get("code"),
            "error": extra.get("error") or ("Switch cancelled" if status == "cancelled" else None),
            "notice": rec["notice"],
            "retry_at": _iso(rec["start"] + retry_in) if retry_in else None,
            "error_detail": None,
            "admin_hint": None,
        }

    def _fallbacks(self) -> None:
        """A rejected load loads the default back once (CHAT-MODEL-15)."""
        for rec in list(self.switches):
            v = self.view(rec)
            failed_for = (
                time.time() - datetime.fromisoformat(v["finished_at"]).timestamp()
                if v["finished_at"]
                else 0
            )
            # The server loads the default back a moment after the failure.
            if (
                v["status"] == "failed"
                and v["error_code"] == "load_rejected"
                and not rec.get("fb")
                and failed_for > 2.5
            ):
                rec["fb"] = True
                self.loaded = None
                fb = self._new("gemma", reason="fallback", mine=False)
                fb["from"] = None

    def slot(self) -> dict[str, Any]:
        self._fallbacks()
        running = None
        for rec in reversed(self.switches):
            v = self.view(rec)
            if v["status"] in ("waiting", "unloading", "loading", "warming"):
                running = v
                break
        models = []
        for m in (GEMMA, QWEN):
            loaded = self.loaded == m["id"]
            models.append(
                {
                    **m,
                    "state": "loaded" if loaded else "loadable",
                    "state_text": "Loaded" if loaded else "About 9 s to load",
                    "estimate_seconds": 9.0,
                    "last_load_seconds": 8.6,
                    "failed_until": None,
                }
            )
        return {
            "managed": True,
            "loaded": self.loaded,
            "loaded_label": MODELS[self.loaded]["label"] if self.loaded else None,
            "placement": "gpu" if self.loaded else None,
            "switching": running,
            "queue_length": 0,
            "running_turns": 0,
            "others_using": False,
            "busy": False,
            "busy_message": None,
            "paused_until": None,
            "lock_to_default": False,
            "thinking_allowed": True,
            "default_model": "gemma",
            "models": models,
            "health": [],
        }

    # ---- routes ---------------------------------------------------------------

    def install(self, page: Page) -> None:
        page.route(re.compile(r".*/api/assistant/model(\?.*)?$"), self._slot_route)
        page.route(re.compile(r".*/api/assistant/model/events(\?.*)?$"), self._events_route)
        page.route(re.compile(r".*/api/assistant/model/warm$"), self._warm_route)
        page.route(re.compile(r".*/api/assistant/model/switches.*"), self._switch_route)

    def _json(self, route: Route, body: Any, status: int = 200) -> None:
        route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

    def _slot_route(self, route: Route) -> None:
        self._json(route, self.slot())

    def _warm_route(self, route: Route) -> None:
        self._json(route, None)

    def _events_route(self, route: Route) -> None:
        """The stream as one short response: the page reconnects about once a
        second while events arrive, so each phase reaches it within ~1 s."""
        events = [{"kind": "slot", "slot": self.slot()}]
        if self.switches:
            events.append({"kind": "switch", "switch": self.view(self.switches[-1])})
        body = "".join(
            f"id: {i}\nevent: {e['kind']}\ndata: {json.dumps(e)}\n\n" for i, e in enumerate(events)
        )
        route.fulfill(status=200, content_type="text/event-stream", body=body)

    def _switch_route(self, route: Route) -> None:
        req = route.request
        url = req.url.split("?")[0]
        if req.method == "GET":
            self._json(route, {"items": [], "total": 0, "limit": 5, "offset": 0})
            return
        m = re.search(r"/switches/(msw_\d+)/(cancel|retry)$", url)
        if m:
            rec = next(r for r in self.switches if r["id"] == m.group(1))
            if m.group(2) == "cancel":
                rec["cancelled_at"] = time.time()
                if self.loaded is None and rec["from"]:
                    label = MODELS[rec["from"]]["label"]
                    rec["notice"] = f"{label} was unloaded. Going back takes about 9 s"
                    self.loaded = rec["from"]
                self._json(route, self.view(rec))
            else:
                self.scenario = "normal"
                self._json(route, self.view(self._new(rec["to"])))
            return
        body = json.loads(req.post_data or "{}")
        self.picks.append(body["model"])
        self._json(route, self.view(self._new(body["model"])))


@pytest.fixture
def slot() -> FakeSlot:
    return FakeSlot()


def open_chat(visit: Visit, slot: FakeSlot) -> Page:
    slot.install(visit.page)
    page = open_assistant(visit)
    if visit.phone and not page.locator("app-composer textarea").is_visible():
        page.get_by_role("button", name="New chat").first.click()
    expect(page.locator("app-composer textarea")).to_be_visible()
    return page


def strip(page: Page):
    return page.locator('[data-region="model-switch"]')


def shot(page: Page, name: str, viewport: str) -> None:
    if SHOTS is None:
        return
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}-{viewport}.png"))


def pick(page: Page, label: str) -> None:
    page.locator("app-model-picker .trigger").click()
    page.get_by_role("radio", name=re.compile(label)).click()


def test_picker_and_a_switch_with_each_phase(browse, stack, viewport, slot):
    """CHAT-MODEL-3, -31, -32, -39: the picker lists both models with a hint
    each, Gemma 4 12B is the default, and a switch walks through each phase
    in words until "Qwen3.5 9B is ready"."""
    visit = browse(chat_person(stack, viewport, "model-switch"))
    page = open_chat(visit, slot)
    trigger = page.locator("app-model-picker .trigger")
    expect(trigger).to_contain_text("Gemma 4 12B")
    trigger.click()
    dialog = page.get_by_role("dialog", name="Model for this chat")
    expect(dialog).to_contain_text("Quickest to answer and best at reading charts")
    expect(dialog).to_contain_text("Lighter on the GPU and writes faster once it starts")
    expect(page.get_by_role("radio", name=re.compile("Gemma 4 12B"))).to_have_attribute(
        "aria-checked", "true"
    )
    shot(page, "01-picker", viewport)
    page.get_by_role("radio", name=re.compile("Qwen3.5 9B")).click()
    expect(strip(page)).to_contain_text("Unloading Gemma 4 12B")
    shot(page, "02-unloading", viewport)
    expect(strip(page)).to_contain_text("Loading Qwen3.5 9B", timeout=5_000)
    expect(strip(page)).to_contain_text("(usually about 9 s)")
    expect(page.get_by_role("button", name="Cancel switch")).to_be_visible()
    box = page.get_by_role("button", name="Cancel switch").bounding_box()
    assert box is not None and box["height"] >= 44 and box["width"] >= 44
    shot(page, "03-loading", viewport)
    expect(strip(page)).to_contain_text("Warming up Qwen3.5 9B", timeout=8_000)
    shot(page, "04-warming", viewport)
    expect(strip(page)).to_contain_text("Qwen3.5 9B is ready", timeout=5_000)
    shot(page, "05-ready", viewport)
    expect(strip(page)).to_have_count(0, timeout=6_000)
    expect(trigger).to_contain_text("Qwen3.5 9B")
    # The strip never sideways-scrolls the page on a phone (CHAT-MODEL-31).
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_thinking_switch(browse, stack, viewport, slot):
    """CHAT-THINK-1, -3, -13: Thinking is a switch, off by default, and
    turning it on says what it costs on the chat's model."""
    visit = browse(chat_person(stack, viewport, "model-think"))
    page = open_chat(visit, slot)
    think = page.get_by_role("switch", name="Thinking")
    expect(think).to_have_attribute("aria-checked", "false")
    think.click()
    expect(think).to_have_attribute("aria-checked", "true")
    expect(page.locator(".think-note")).to_contain_text(
        "Thinking makes answers slower: about 3 s before the answer starts with Gemma 4 12B"
    )
    shot(page, "06-thinking-on", viewport)


def test_load_hang_then_cancel(browse, stack, viewport, slot):
    """CHAT-MODEL-5, -7: a load past twice the estimate says Taking longer
    than usual, and Cancel switch goes back, loading the old model again."""
    slot.scenario = "hang"
    slot.estimate = 1.5
    visit = browse(chat_person(stack, viewport, "model-hang"))
    page = open_chat(visit, slot)
    pick(page, "Qwen3.5 9B")
    expect(strip(page)).to_contain_text("Taking longer than usual", timeout=10_000)
    shot(page, "07-load-slow", viewport)
    page.get_by_role("button", name="Cancel switch").click()
    expect(strip(page)).to_contain_text("Switch cancelled")
    expect(strip(page)).to_contain_text("Gemma 4 12B was unloaded. Going back takes about 9 s")
    shot(page, "08-cancelled-going-back", viewport)


def test_load_fails_and_falls_back(browse, stack, viewport, slot):
    """CHAT-MODEL-15: a rejected load says so, the default loads back, and
    the failure stays readable under that progress."""
    slot.scenario = "fail"
    visit = browse(chat_person(stack, viewport, "model-fail"))
    page = open_chat(visit, slot)
    pick(page, "Qwen3.5 9B")
    expect(strip(page)).to_contain_text(
        "Qwen3.5 9B could not load. The model file may be damaged", timeout=10_000
    )
    shot(page, "09-load-failed", viewport)
    expect(strip(page)).to_contain_text("Loading Gemma 4 12B", timeout=6_000)
    shot(page, "10-fallback-loading", viewport)
    expect(strip(page)).to_contain_text("Gemma 4 12B is ready", timeout=8_000)


def test_model_server_down(browse, stack, viewport, slot):
    """CHAT-MODEL-12: the server not answering counts down to its retry,
    and Retry now starts the switch again."""
    slot.scenario = "down"
    visit = browse(chat_person(stack, viewport, "model-down"))
    page = open_chat(visit, slot)
    pick(page, "Qwen3.5 9B")
    expect(strip(page)).to_contain_text(
        re.compile(r"The model server is not answering\. Retrying in 1\d s")
    )
    shot(page, "11-server-down", viewport)
    page.get_by_role("button", name="Retry now").click()
    expect(strip(page)).to_contain_text(re.compile("Unloading Gemma 4 12B|Loading Qwen3.5 9B"))


def test_not_enough_memory(browse, stack, viewport, slot):
    """CHAT-MODEL-16: low memory stops the switch before anything unloads."""
    slot.scenario = "low_memory"
    visit = browse(chat_person(stack, viewport, "model-mem"))
    page = open_chat(visit, slot)
    pick(page, "Qwen3.5 9B")
    expect(strip(page)).to_contain_text(
        "Not enough free memory on the server to load Qwen3.5 9B. Try again in a few minutes"
    )
    shot(page, "12-low-memory", viewport)


def test_held_message_and_waiting(browse, stack, viewport, slot):
    """CHAT-MODEL-8, -25: waiting behind another chat says so, and a message
    sent during the switch waits as "Sends when Qwen3.5 9B is ready"."""
    slot.scenario = "waiting"
    visit = browse(chat_person(stack, viewport, "model-held"))
    page = open_chat(visit, slot)
    pick(page, "Qwen3.5 9B")
    expect(strip(page)).to_contain_text(
        "Waiting for the model: another chat is using Gemma 4 12B. "
        "Your switch starts after 1 request, about 40 s"
    )
    shot(page, "13-waiting", viewport)
    send(page, "Hello while it loads")
    expect(page.locator("app-user-message .local-line").last).to_contain_text(
        "Sends when Qwen3.5 9B is ready"
    )
    shot(page, "14-held-message", viewport)
    expect(page.locator("app-message-answer").last).to_be_visible(timeout=15_000)


def test_pick_during_a_streaming_answer(browse, stack, viewport, slot):
    """CHAT-MODEL-9: a pick during an answer never interrupts it: the button
    says "Qwen3.5 9B after this answer" and the switch starts when it ends."""
    visit = browse(chat_person(stack, viewport, "model-stream"))
    page = open_chat(visit, slot)
    send(page, "Tell me a long story [[scenario:long]]")
    expect(page.locator("app-composer .send[data-mode='stop']")).to_be_visible()
    pick(page, "Qwen3.5 9B")
    expect(page.locator("app-model-picker .trigger")).to_contain_text(
        "Qwen3.5 9B after this answer"
    )
    shot(page, "15-after-this-answer", viewport)
    assert slot.picks == []
    expect(page.locator("app-composer .send[data-mode='send']")).to_be_visible(timeout=30_000)
    expect(strip(page)).to_contain_text(re.compile("Unloading|Loading"), timeout=5_000)
    assert slot.picks == ["qwen"]
    answer = page.locator("app-message-answer").last
    expect(answer.locator(".model")).to_have_text(re.compile("Gemma 4 12B|gemma"))


def test_partial_gpu_warning(browse, stack, viewport, slot):
    """CHAT-MODEL-18: a model partly on the processor says answers will be slow."""
    slot.scenario = "partial"
    visit = browse(chat_person(stack, viewport, "model-partial"))
    page = open_chat(visit, slot)
    pick(page, "Qwen3.5 9B")
    expect(strip(page)).to_contain_text(
        "Qwen3.5 9B is running partly on the processor, so answers will be slow", timeout=8_000
    )
    shot(page, "16-partial-gpu", viewport)


def test_announcements_on_a_phone(browse, stack, slot, request):
    """CHAT-MODEL-32, CHAT-MODEL-37: at 360x640 the status region announces
    the switch once per phase and never the ticking seconds."""
    if request.node.callspec.params.get("viewport") == "desktop":
        pytest.skip("the phone run covers it")
    visit = browse(chat_person(stack, "phone", "model-a11y"))
    visit.page.set_viewport_size({"width": 360, "height": 640})
    page = open_chat(visit, slot)
    page.evaluate(
        """() => {
          window.__said = [];
          const seen = new Set();
          const obs = new MutationObserver(() => {
            for (const el of document.querySelectorAll('[role="status"], [aria-live]')) {
              const t = (el.textContent || '').trim();
              if (t && !seen.has(t)) { seen.add(t); window.__said.push(t); }
            }
          });
          obs.observe(document.body, { subtree: true, childList: true, characterData: true });
        }"""
    )
    pick(page, "Qwen3.5 9B")
    expect(strip(page)).to_contain_text("Qwen3.5 9B is ready", timeout=12_000)
    said = page.evaluate("window.__said")
    assert "Switching to Qwen3.5 9B" in said
    assert "Qwen3.5 9B is ready" in said
    assert not any(re.search(r"\d+ s\b", s) and "Loading" in s for s in said)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_record_switch_video(browser, stack, slot):
    """Records a short video of a switch with its progress, when shots are on."""
    if SHOTS is None:
        pytest.skip("set STONKS_E2E_SHOTS to record")
    from tests.e2e.conftest import VIEWPORTS

    person = chat_person(stack, "desktop", "model-video")
    context = browser.new_context(
        viewport=VIEWPORTS["desktop"],
        base_url=stack.base_url,
        service_workers="block",
        record_video_dir=str(SHOTS / "video"),
        record_video_size=VIEWPORTS["desktop"],
    )
    visit = Visit(stack, context, context.new_page(), None, "desktop")  # type: ignore[arg-type]
    visit.sign_in(person)
    page = open_chat(visit, slot)
    page.wait_for_timeout(800)
    pick(page, "Qwen3.5 9B")
    expect(strip(page)).to_contain_text("Qwen3.5 9B is ready", timeout=12_000)
    page.wait_for_timeout(3_500)
    video = page.video
    context.close()
    assert video is not None
    (SHOTS / "switch.webm").write_bytes(Path(video.path()).read_bytes())
