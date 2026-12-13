"""Prompts go to the configured model endpoint and nowhere else
(REQ-QUAL-PRIV-10): not even when that server answers with a redirect."""

from __future__ import annotations

import ast
from pathlib import Path

import anyio
import httpx2
import pytest

import stonks.assistant
from stonks.assistant.model import ChatMessage, ModelError, OpenAICompatibleModel
from stonks.assistant.ollama import OllamaChatModel


@pytest.mark.parametrize("status", [301, 302, 307, 308])
@pytest.mark.parametrize("kind", ["openai", "ollama"])
def test_a_redirect_never_carries_the_prompt_elsewhere(kind: str, status: int):
    hosts: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        hosts.append(request.url.host)
        return httpx2.Response(status, headers={"location": "http://elsewhere.test/v1"})

    transport = httpx2.MockTransport(handler)
    if kind == "openai":
        model = OpenAICompatibleModel("http://llm.local/v1", "m", transport=transport)
    else:
        model = OllamaChatModel(
            "http://llm.local/v1",
            "m",
            num_ctx=1024,
            keep_alive="1m",
            connect_timeout=1.0,
            options={},
            transport=transport,
        )

    async def go() -> None:
        async for _ in model.stream(
            [ChatMessage("user", "my positions")], [], max_tokens=8, temperature=0.1
        ):
            pass

    with pytest.raises(ModelError):
        anyio.run(go)
    assert set(hosts) == {"llm.local"}


def test_only_the_model_clients_open_connections():
    """The assistant package has three modules that speak HTTP to the model
    server, each with the configured address. A new one is a new way out for
    a prompt, so it has to be added here on purpose."""
    root = Path(stonks.assistant.__file__).parent
    found = set()
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("AsyncClient", "Client", "urlopen", "create_connection")
            ):
                found.add(path.relative_to(root).as_posix())
    assert found <= {"model.py", "ollama.py", "model_server.py", "tools.py"}
    # tools.py reaches the app itself in process, never a network address
    assert "ASGITransport" in (root / "tools.py").read_text(encoding="utf-8")
