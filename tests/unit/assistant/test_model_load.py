"""Model loads run to the end: a caller's bound never closes the load's
connection, because Ollama aborts a load whose client leaves ("client
connection closed before llama-server finished loading, aborting load",
incident 2026-12-08: a slow disk took over 90 s and every load was cut).
P49: each wait is bounded, the load itself has a long ceiling."""

from __future__ import annotations

import asyncio

import httpx2
import pytest

from stonks.assistant.model_load import ModelLoads
from stonks.assistant.model_server import OllamaServer, ServerTimeout
from stonks.assistant.ollama import OllamaProbe

MODEL = "gemma4:12b-it-q4_K_M"


class SlowLoad:
    """A fake Ollama whose load answers only when ``release`` is set, and
    which records a closed connection as an aborted load."""

    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.generates = 0
        self.aborted = 0
        self.finished = 0

    def transport(self) -> httpx2.MockTransport:
        async def handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.path != "/api/generate":
                return httpx2.Response(200, json={"models": []})
            self.generates += 1
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                self.aborted += 1
                raise
            self.finished += 1
            return httpx2.Response(200, json={"model": MODEL, "done": True, "done_reason": "load"})

        return httpx2.MockTransport(handler)


def test_a_wait_past_its_bound_leaves_the_load_running() -> None:
    async def go() -> None:
        fake = SlowLoad()
        loads = ModelLoads()
        server = OllamaServer(
            "http://ollama:11434/v1",
            num_ctx=32768,
            keep_alive="15m",
            transport=fake.transport(),
            loads=loads,
        )
        with pytest.raises(ServerTimeout, match="still loading"):
            await server.load(MODEL, bound=0.05)
        assert loads.running(server.root, MODEL)
        await asyncio.sleep(0.05)
        assert fake.aborted == 0
        fake.release.set()
        await loads.join(server.root, MODEL)
        assert fake.finished == 1 and fake.aborted == 0
        assert not loads.running(server.root, MODEL)

    asyncio.run(go())


def test_a_cancelled_caller_never_aborts_the_load() -> None:
    async def go() -> None:
        fake = SlowLoad()
        loads = ModelLoads()
        server = OllamaServer(
            "http://ollama:11434",
            num_ctx=32768,
            keep_alive="15m",
            transport=fake.transport(),
            loads=loads,
        )
        caller = asyncio.create_task(server.load(MODEL, bound=60))
        await asyncio.sleep(0.02)
        caller.cancel()  # what asyncio.wait_for in the slot does past its bound
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert loads.running(server.root, MODEL)
        fake.release.set()
        await loads.join(server.root, MODEL)
        assert fake.aborted == 0 and fake.finished == 1

    asyncio.run(go())


def test_warm_and_load_share_one_request() -> None:
    async def go() -> None:
        fake = SlowLoad()
        loads = ModelLoads()
        probe = OllamaProbe("http://ollama:11434/v1", transport=fake.transport(), loads=loads)
        server = OllamaServer(
            "http://ollama:11434/v1",
            num_ctx=32768,
            keep_alive="15m",
            transport=fake.transport(),
            loads=loads,
        )
        assert probe.start_warm(MODEL, "30m", num_ctx=32768) is True
        assert probe.start_warm(MODEL, "30m", num_ctx=32768) is False  # already loading
        waiter = asyncio.create_task(server.load(MODEL, bound=10))
        await asyncio.sleep(0.02)
        assert fake.generates == 1
        fake.release.set()
        await waiter
        assert fake.generates == 1 and fake.finished == 1

    asyncio.run(go())


def test_loading_since_reports_the_running_load() -> None:
    async def go() -> None:
        fake = SlowLoad()
        loads = ModelLoads()
        probe = OllamaProbe("http://ollama:11434", transport=fake.transport(), loads=loads)
        assert loads.since(probe.base_url, MODEL) is None
        probe.start_warm(MODEL, "30m", num_ctx=32768)
        await asyncio.sleep(0)
        assert loads.since(probe.base_url, MODEL) is not None
        fake.release.set()
        await loads.join(probe.base_url, MODEL)
        assert loads.since(probe.base_url, MODEL) is None

    asyncio.run(go())


def test_the_ceiling_still_bounds_a_hung_load() -> None:
    async def go() -> None:
        fake = SlowLoad()
        loads = ModelLoads(ceiling_seconds=0.05)
        server = OllamaServer(
            "http://ollama:11434",
            num_ctx=32768,
            keep_alive="15m",
            transport=fake.transport(),
            loads=loads,
        )
        with pytest.raises(ServerTimeout):
            await server.load(MODEL, bound=5)
        assert not loads.running(server.root, MODEL)

    asyncio.run(go())


def test_a_failed_load_is_not_cached() -> None:
    async def go() -> None:
        calls = 0

        async def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx2.Response(500, json={"error": "llama runner process has terminated"})
            return httpx2.Response(200, json={"done": True, "done_reason": "load"})

        loads = ModelLoads()
        server = OllamaServer(
            "http://ollama:11434",
            num_ctx=32768,
            keep_alive="15m",
            transport=httpx2.MockTransport(handler),
            loads=loads,
        )
        with pytest.raises(Exception, match="terminated"):
            await server.load(MODEL, bound=5)
        await server.load(MODEL, bound=5)
        assert calls == 2

    asyncio.run(go())


def test_a_load_and_its_warm_up_ask_for_the_chats_window() -> None:
    """Without the window Ollama picks its own (4k on a small card), and the
    warm-up would load the model a second time."""
    from stonks.assistant.settings import AssistantConfig
    from stonks.assistant.slot import _ollama_server
    from tests.fakes.ollama_server import FakeOllama

    model = "qwen3.5:9b-q4_K_M"
    cfg = AssistantConfig(base_url="http://ollama:11434", num_ctx=16384, keep_alive="7m")

    async def go() -> None:
        fake = FakeOllama()
        server = _ollama_server(cfg)
        assert isinstance(server, OllamaServer)
        server._transport = fake.transport()
        server._loads = ModelLoads()
        await server.load(model, bound=5)
        await server.warm(model, bound=5)
        assert fake.loaded[model]["context_length"] == 16384 and fake.loads == 1
        assert [b["keep_alive"] for p, b in fake.requests if p == "/api/generate"] == ["7m", "7m"]

    asyncio.run(go())
