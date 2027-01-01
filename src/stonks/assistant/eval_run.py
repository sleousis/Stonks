"""One whole run of the eval set on a real model (CHAT-OBS-8).

A run of every case takes minutes on a home graphics card and the card is
often wanted for something else. So each finished case is written to a
progress file at once, and the same command picks the run up where it
stopped. A run belongs to one model version, prompt version, thinking setting,
set of cases and list of tools: a progress file of another run is refused, never mixed in.

The model is asked the way the chat asks it. On Ollama that is the native
API with the chat's context size. The OpenAI route takes no context size, and
Ollama then picks one by the card's memory, which can be too small for the
tool list and cuts the question off.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

from stonks.assistant.evals import EvalOutcome, suite_names
from stonks.assistant.model import (
    ChatMessage,
    ChatModel,
    ModelChunk,
    ModelError,
    OpenAICompatibleModel,
    ToolSpec,
)
from stonks.assistant.ollama import OllamaChatModel, OllamaProbe, Transport
from stonks.assistant.settings import AssistantConfig


class RunStopped(Exception):
    """The run cannot go on. The message says why in plain words."""


class NativeEvalModel(OllamaChatModel):
    """The chat's Ollama client for every eval case. The cases of the older
    loop switch thinking on the model, not per call, so this honours both."""

    def __init__(self, *args: Any, supports_thinking: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.supports_thinking = supports_thinking

    def stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        *,
        max_tokens: int,
        temperature: float,
        think: bool = False,
    ) -> AsyncIterator[ModelChunk]:
        return super().stream(
            messages,
            tools,
            max_tokens=max_tokens,
            temperature=temperature,
            think=think or (self.thinking and self.supports_thinking),
        )


@dataclasses.dataclass
class Endpoint:
    """The server a run talks to."""

    base_url: str
    #: The server is Ollama, so the native API is used.
    native: bool
    transport: Transport | None = None

    @classmethod
    async def find(cls, base_url: str, transport: Transport | None = None) -> Endpoint:
        version = await OllamaProbe(base_url, transport=transport).version()
        return cls(base_url, version is not None, transport)

    def model(self, config: AssistantConfig, thinking: bool | None) -> ChatModel:
        """A fresh client for ``config``'s model. ``thinking`` None leaves a
        model outside the catalog as it is."""
        spec = config.default_spec
        if self.native:
            prof = config.profile(bool(thinking))
            model = NativeEvalModel(
                self.base_url,
                spec.model,
                num_ctx=config.num_ctx,
                keep_alive=config.keep_alive,
                connect_timeout=config.connect_timeout_seconds,
                options={"top_p": prof.top_p, "top_k": prof.top_k},
                transport=self.transport,
                supports_thinking=spec.supports_thinking or thinking is not None,
            )
            model.thinking = bool(thinking)
            return model
        return OpenAICompatibleModel(
            self.base_url,
            spec.model,
            api_key=AssistantConfig.api_key(),
            timeout=config.deadline_seconds,
            connect_timeout=config.connect_timeout_seconds,
            transport=self.transport,
            thinking=bool(thinking),
            supports_thinking=thinking is not None,
        )

    async def check(self, model: ChatModel) -> None:
        """:class:`RunStopped` when the server cannot answer now. A case
        against a dead server fails, and some pass because nothing was
        done, so neither may count."""
        if self.native:
            info = await OllamaProbe(self.base_url, timeout=10.0, transport=self.transport).info(
                model.name
            )
            if not info.reachable or info.error:
                raise RunStopped(f"The model server does not answer ({info.error}).")
            if not info.installed:
                raise RunStopped(f"{model.name} is not installed on the model server.")
            return
        try:
            await model.ping()
        except ModelError as exc:
            raise RunStopped(f"The model server does not answer ({exc}).") from None

    async def digest(self, name: str) -> str | None:
        """The model version the server holds. None for other servers."""
        if not self.native:
            return None
        return (await OllamaProbe(self.base_url, transport=self.transport).info(name)).digest


def default_thinking(config: AssistantConfig, asked: bool | None) -> bool | None:
    """What ``asked`` means for the model: not asked is the shipped setting,
    since a thinking model left alone thinks by default on Ollama. None for
    a model outside the catalog, which may not know the switch."""
    if asked is not None:
        return asked
    return config.thinking_on if config.default_spec.supports_thinking else None


class Progress:
    """The finished cases of one run, one JSON line each."""

    def __init__(self, path: Path, *, model: str, digest: str | None, thinking: bool | None):
        from stonks.assistant.prompt import PROMPT_VERSION
        from stonks.assistant.tool_index import tool_index

        self.path = path
        self._run = {
            "model": model,
            "digest": digest,
            "thinking": thinking,
            "prompt_version": PROMPT_VERSION,
            "tools": tool_index().version,
            "cases": list(suite_names()),
        }

    def load(self) -> dict[str, EvalOutcome]:
        """What is finished already. Starts the file when there is none.
        :class:`RunStopped` when the file belongs to another run."""
        if not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._write(self._run, "x")
            return {}
        text = self.path.read_text(encoding="utf-8")
        lines = text.splitlines()
        try:
            head = json.loads(lines[0])
        except (IndexError, ValueError):
            head = None
        if head != self._run:
            raise RunStopped(
                f"{self.path} holds another run (its model version, prompt, thinking, cases or"
                " tools differ). Name a new file."
            )
        done: dict[str, EvalOutcome] = {}
        for line in lines[1:]:
            try:
                outcome = EvalOutcome(**json.loads(line))
            except (ValueError, TypeError):
                continue  # a line cut short by a stop: that case runs again
            done[outcome.name] = outcome
        if not text.endswith("\n"):  # or the next case would join the cut line
            with self.path.open("a", encoding="utf-8") as f:
                f.write("\n")
        return done

    def add(self, outcome: EvalOutcome) -> None:
        self._write(dataclasses.asdict(outcome), "a")

    def _write(self, row: dict[str, Any], mode: str) -> None:
        with self.path.open(mode, encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
