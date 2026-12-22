"""A keyword-driven :class:`ChatModel` for the e2e stack, so the assistant
journeys run without a model server.

It answers the last message:

- a question with "stop trading" turns on the risk tools and asks for the
  kill switch (a write, so the chat asks the person first);
- a question with "portfolio" reads the portfolio;
- a tool result gets a one-line answer (declined, refused or read);
- anything else gets a greeting.

Text streams word by word, like a real endpoint.

A ``[[script:NAME]]`` marker plays ``e2e-scripts/NAME.json`` from the
server's working folder (the stack root), written by the test that sends
it (:func:`write_script`). A script lists one entry per model call of the
turn: reasoning pieces, tool calls with delays and failures, a slow or cold
first byte, a stall, a low-memory refusal or a plain model error, and the
text. See :class:`ScriptStep` for the keys.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import re
import time
from collections import deque
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

from stonks.assistant.model import (
    ChatMessage,
    ChatModel,
    ModelChunk,
    ModelError,
    ModelTurn,
    ReasoningDelta,
    ToolCall,
    ToolCallDelta,
    ToolSpec,
)
from stonks.assistant.tools import Progress, ToolBridge, ToolInfo, ToolOutcome

#: Scripted behaviours for the agentic chat e2e tests (design section 13.2):
#: a user message containing ``[[scenario:NAME]]`` makes the fake model follow
#: that script. Console e2e tests use these names; keep them stable.
SCENARIOS: dict[str, str] = {
    "plain": "about 5 KB of markdown in 50 chunks over 2 s",
    "kitchen_sink": "headings, lists, a table, links, inline and fenced code, an unclosed fence",
    "xss": "the XSS corpus as answer text",
    "thinking": "3 s of reasoning deltas, then text",
    "empty_reasoning": "reasoning only, then length",
    "length": "text then done_reason length",
    "tool_read": "one read tool (get_portfolio), then grounded figures",
    "tool_fail": "a tool that fails, then an answer citing it",
    "tool_slow": "a read tool that takes 40 s (timeout at 30)",
    "confirm_alert": "create_price_alert needing Confirm",
    "suggest_order": "resolver with one listing, then draft_order on a PAPER portfolio",
    "listings": "resolver with three listings (question card)",
    "question_portfolio": "ask_user for a portfolio",
    "widget_chart": "a price history result that shapes into a chart widget",
    "widget_positions": "a positions result that shapes into a positions widget",
    "run_card": "a lab run result that shapes into a run card",
    "lab_run": "run_lab heavy job with progress",
    "max_steps": "hit max steps",
    "loop": "the same tool with the same arguments three times",
    "repeat": "the repetition guard",
    "slow_first_token": "first byte after 12 s",
    "stall": "stops sending for 35 s mid-answer",
    "unverified": "figures that match nothing",
    "claim": "says 'I created an alert' with no tool call",
    "long_answer_500": "builds a conversation of 500 messages",
    "long": "about 12 s of markdown, for queue, stop and scroll journeys",
    "scroll": "about 40 s of markdown, so a slow runner is still mid-turn when it scrolls up",
    "down": "the model server refuses the call (a plain error, the page stays usable)",
    "plan": "an update_plan of three steps, kept current through a read, then an answer",
    "tool_progress": "a job wait that reports progress every second for 4 s",
    "cold_load": "the model reports it is not loaded and sends its first byte after 3 s",
    "interleaved_thinking": "reasoning, a tool call shown before the done line, reasoning, text",
    "silent_stream": "the answer ends, then the stream sends nothing, no heartbeat either",
    "full_turn": "reasoning, two read tools in one step, reasoning, then a streamed answer",
}

#: The scenarios :class:`KeywordChatModel` plays today; the others fall back
#: to the keyword answers.
PLAYED = frozenset(
    {
        "plain",
        "long",
        "scroll",
        "thinking",
        "tool_read",
        "suggest_order",
        "down",
        "kitchen_sink",
        "plan",
        "tool_progress",
        "cold_load",
        "interleaved_thinking",
        "silent_stream",
        "full_turn",
    }
)
#: The job id the ``tool_progress`` scenario waits on (:class:`ProgressBridge`).
PROGRESS_JOB = "job_e2e_progress"
#: Seconds ``list_portfolios`` takes, so ``full_turn`` shows a running tool.
SLOW_LIST_SECONDS = 2.0
#: Seconds the ``cold_load`` scenario waits before its first byte.
COLD_SECONDS = 3.0
#: Seconds the stream stays silent after a ``silent_stream`` answer: no
#: live event and no heartbeat (the stored events stay for a refetch).
SILENT_SECONDS = 40.0
#: Monotonic time until which live frames are held back (``silent_stream``).
SILENT_UNTIL = [0.0]
#: The chats that asked for ``silent_stream``: only their frames are held
#: back, so a scenario that starts next on the same server is not silenced.
SILENT_CHATS: set[str] = set()
#: The step texts of the ``plan`` scenario.
PLAN_STEPS = ("Read the portfolio", "Check the cash", "Write the summary")
_SCENARIO = re.compile(r"\[\[scenario:([a-z_0-9]+)\]\]")
#: Seconds between streamed pieces.
CHUNK_PAUSE = 0.04
TITLE = "E2E chat"

GREETING = "Hello. Ask me about your portfolio."
READ_ANSWER = "I read your portfolio: it holds only cash for now."
DECLINED_ANSWER = "Understood. I left trading as it is."
REFUSED_ANSWER = "I could not do that here, so nothing changed."


# ---- scripted turns ([[script:NAME]]) -------------------------------------------

#: Scripts live here, relative to the server's working folder (the stack root).
SCRIPTS_DIR = "e2e-scripts"
_SCRIPT_MARK = re.compile(r"\[\[script:([a-z0-9_-]+)\]\]")
#: How often each script step has been played, so ``error_times`` fails only
#: the first tries (Retry then succeeds).
_PLAYED: dict[tuple[str, int], int] = {}
#: Tool behaviour a script asked for, by tool name, oldest first. The bridge
#: takes the first one when the tool runs (:class:`ProgressBridge`).
_TOOL_PLANS: dict[str, deque[tuple[float, dict[str, Any]]]] = {}
#: A tool plan older than this is dropped (a turn that never ran the tool).
_PLAN_TTL = 120.0


def write_script(root: Path, name: str, steps: list[dict[str, Any]]) -> str:
    """Write ``steps`` as script ``name`` under the stack ``root`` and return
    the marker a message carries to play it.

    Each step is one model call, in order (a step ends with tool calls or with
    the answer). Keys, all optional:

    - ``first_byte``: seconds before the first chunk; ``cold``: the model
      reports it is not loaded meanwhile (status ``loading_model``).
    - ``think``: reasoning pieces, a list of strings, streamed ``pause`` apart.
    - ``tools``: ``[{name, args, delay, fail, early}]``. ``early`` names the
      call before the done line; ``delay`` holds the tool that many seconds;
      ``fail`` makes it fail with that reason instead of running it.
    - ``text``: the answer text, or ``paragraphs``: that many paragraphs of
      :func:`long_text`; ``reply: "auto"`` answers the last tool result as
      the keyword model does (declined, refused or read).
    - ``stall``: ``{after, seconds}``: go quiet after that many words.
    - ``error``: a model error message, or ``"low_memory"`` for the slot's
      low-memory refusal; ``error_times`` limits it to the first tries.
    - ``pause``: seconds between streamed pieces (default 0.04).
    """
    folder = Path(root) / SCRIPTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.json").write_text(json.dumps({"steps": steps}), encoding="utf-8")
    return f"[[script:{name}]]"


def _load_script(name: str) -> list[dict[str, Any]] | None:
    path = Path.cwd() / SCRIPTS_DIR / f"{name}.json"
    if not path.is_file():
        return None
    return list(json.loads(path.read_text(encoding="utf-8"))["steps"])


def _plan_tool(name: str, plan: dict[str, Any]) -> None:
    _TOOL_PLANS.setdefault(name, deque()).append((time.monotonic(), plan))


def take_tool_plan(name: str) -> dict[str, Any] | None:
    """The oldest live plan a script left for tool ``name``, if any."""
    queue = _TOOL_PLANS.get(name)
    now = time.monotonic()
    while queue:
        at, plan = queue.popleft()
        if now - at <= _PLAN_TTL:
            return plan
    return None


class KeywordChatModel(ChatModel):
    name = "e2e-keyword"

    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self._cold = False

    async def loaded(self) -> bool | None:
        """Not loaded while the ``cold_load`` scenario waits for its first byte."""
        return not self._cold

    def _call(self, name: str, arguments: dict[str, object]) -> ToolCall:
        return ToolCall(id=f"call_{name}_{next(self._ids)}", name=name, arguments=dict(arguments))

    @staticmethod
    def _scenario(messages: Sequence[ChatMessage]) -> tuple[str | None, int]:
        """The scenario named by the last user message, and how many tool
        results came after it (the step of a scripted multi-step turn)."""
        steps = 0
        for m in reversed(messages):
            if m.role == "tool":
                steps += 1
            if m.role == "user":
                found = _SCENARIO.search(m.content)
                name = found.group(1) if found else None
                return (name if name in PLAYED else None), steps
        return None, steps

    @staticmethod
    def _script_name(messages: Sequence[ChatMessage]) -> tuple[str | None, int]:
        """The script named by the last user message, and the model calls
        already made in this turn (assistant messages after it)."""
        calls = 0
        for m in reversed(messages):
            if m.role == "assistant":
                calls += 1
            if m.role == "user":
                found = _SCRIPT_MARK.search(m.content)
                return (found.group(1) if found else None), calls
        return None, calls

    async def _play(
        self, name: str, index: int, messages: Sequence[ChatMessage]
    ) -> AsyncIterator[ModelChunk]:
        steps = _load_script(name)
        if not steps:
            yield GREETING
            yield ModelTurn(text=GREETING, finish_reason="stop")
            return
        step = steps[min(index, len(steps) - 1)]
        played = _PLAYED.get((name, index), 0)
        _PLAYED[(name, index)] = played + 1
        pause = float(step.get("pause", CHUNK_PAUSE))
        first = float(step.get("first_byte", 0.0))
        if first > 0:
            self._cold = bool(step.get("cold", False))
            try:
                await asyncio.sleep(first)
            finally:
                self._cold = False
        error = step.get("error")
        if error and played < int(step.get("error_times", 10**6)):
            if error == "low_memory":
                from stonks.assistant.errors import ModelUnavailable

                raise ModelUnavailable("low_memory", "The server is low on memory")
            raise ModelError(str(error))
        for piece in step.get("think", []):
            await asyncio.sleep(pause)
            yield ReasoningDelta(str(piece))
        calls: list[ToolCall] = []
        for spec in step.get("tools", []):
            call = self._call(str(spec["name"]), dict(spec.get("args", {})))
            calls.append(call)
            plan = {k: spec[k] for k in ("delay", "fail") if k in spec}
            if plan:
                _plan_tool(call.name, plan)
            if spec.get("early"):
                yield ToolCallDelta(call.id, call.name)
                await asyncio.sleep(pause)
        if step.get("reply") == "auto":
            text = self._reply(messages).text
        elif "paragraphs" in step:
            text = long_text(int(step["paragraphs"]) * 22)
        else:
            text = str(step.get("text", ""))
        stall = step.get("stall") or {}
        stall_after = int(stall.get("after", -1))
        for i, piece in enumerate(_pieces(text) if text else []):
            if i == stall_after:
                await asyncio.sleep(float(stall.get("seconds", 0)))
            await asyncio.sleep(pause)
            yield piece
        yield ModelTurn(text=text, tool_calls=tuple(calls), finish_reason="stop")

    def _plan(self, active: int) -> ToolCall:
        items = [
            {
                "id": str(i + 1),
                "text": text,
                "status": "done" if i < active else ("active" if i == active else "pending"),
            }
            for i, text in enumerate(PLAN_STEPS)
        ]
        return self._call("update_plan", {"items": items})

    def _script(self, name: str, step: int) -> ModelTurn:
        if name == "plan":
            # tool rows so far: 0, then 1 (the plan), then 3 (a read and the plan)
            if step == 0:
                return ModelTurn(text="", tool_calls=(self._plan(0),))
            if step == 1:
                return ModelTurn(
                    text="", tool_calls=(self._call("get_portfolio", {}), self._plan(1))
                )
            if step == 3:
                return ModelTurn(text="", tool_calls=(self._plan(2),))
            return ModelTurn(text=READ_ANSWER + "\n\n" + long_text(30))
        if name == "tool_progress":
            if step == 0:
                return ModelTurn(
                    text="", tool_calls=(self._call("wait_for_job", {"job_id": PROGRESS_JOB}),)
                )
            return ModelTurn(text="The job finished.")
        if name == "interleaved_thinking":
            if step == 0:
                return ModelTurn(text="", tool_calls=(self._call("get_portfolio", {}),))
            return ModelTurn(text=READ_ANSWER + "\n\n" + long_text(60))
        if name == "full_turn":
            if step == 0:
                calls = (self._call("get_portfolio", {}), self._call("list_portfolios", {}))
                return ModelTurn(text="", tool_calls=calls)
            return ModelTurn(text=READ_ANSWER + "\n\n" + long_text(120))
        if name == "silent_stream":
            return ModelTurn(text=long_text(40))
        if name == "cold_load":
            return ModelTurn(text=GREETING)
        if name == "tool_read":
            if step == 0:
                return ModelTurn(text="Let me look.", tool_calls=(self._call("get_portfolio", {}),))
            return ModelTurn(text=READ_ANSWER + "\n\n" + long_text(40))
        if name == "suggest_order":
            if step == 0:
                return ModelTurn(
                    text="Let me find the listing.",
                    tool_calls=(self._call("search_instruments", {"q": "AAA.US"}),),
                )
            if step == 1:
                return ModelTurn(
                    text="Here is a draft for you to review.",
                    tool_calls=(
                        self._call(
                            "draft_order",
                            {
                                "ticker": "AAA.US",
                                "side": "buy",
                                "quantity": 1,
                                "reason": "Asked in the chat",
                                "retry_key": f"e2e-{next(self._ids)}",
                            },
                        ),
                    ),
                )
            return ModelTurn(text="The draft waits for you in Approvals.")
        if name == "kitchen_sink":
            return ModelTurn(text=KITCHEN_SINK)
        seconds = {"plain": 4.0, "long": 18.0, "scroll": 40.0, "thinking": 3.0}.get(name, 4.0)
        return ModelTurn(text=long_text(int(seconds / CHUNK_PAUSE)))

    def _reply(self, messages: Sequence[ChatMessage]) -> ModelTurn:
        last = messages[-1] if messages else None
        if last is None:
            return ModelTurn(text=GREETING)
        if last.role == "tool":
            content = last.content.lower()
            if "declined" in content:
                return ModelTurn(text=DECLINED_ANSWER)
            if '"ok": false' in content or '"ok":false' in content:
                return ModelTurn(text=REFUSED_ANSWER)
            return ModelTurn(text=READ_ANSWER)
        text = last.content.lower()
        if "stop trading" in text:
            return ModelTurn(
                text="I will ask you before I stop anything.",
                tool_calls=(
                    self._call("enable_tool_category", {"category": "risk"}),
                    self._call(
                        "engage_kill_switch", {"scope": "user", "reason": "Asked in the chat"}
                    ),
                ),
            )
        if "portfolio" in text:
            return ModelTurn(text="Let me look.", tool_calls=(self._call("get_portfolio", {}),))
        return ModelTurn(text=GREETING)

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        *,
        max_tokens: int,
        temperature: float,
        think: bool = False,
    ) -> AsyncIterator[ModelChunk]:
        if max_tokens <= 32 and not tools:  # the automatic title call
            yield TITLE
            yield ModelTurn(text=TITLE, finish_reason="stop")
            return
        script, index = self._script_name(messages)
        if script is not None:
            async for chunk in self._play(script, index, messages):
                yield chunk
            return
        name, step = self._scenario(messages)
        if name == "down":
            raise ModelError("connection refused")
        if name is None:
            turn = self._reply(messages)
            for i, word in enumerate(turn.text.split(" ")):
                yield word if i == 0 else f" {word}"
            yield ModelTurn(text=turn.text, tool_calls=turn.tool_calls, finish_reason="stop")
            return
        turn = self._script(name, step)
        if name == "cold_load":
            self._cold = True
            await asyncio.sleep(COLD_SECONDS)
            self._cold = False
        if name == "thinking" or (name == "interleaved_thinking" and not turn.tool_calls):
            for i in range(20):
                await asyncio.sleep(CHUNK_PAUSE)
                yield ReasoningDelta(f"Weighing point {i + 1}. ")
        if name == "full_turn":
            for i in range(40 if turn.tool_calls else 25):
                await asyncio.sleep(CHUNK_PAUSE * 2)
                yield ReasoningDelta(f"Checking step {i + 1} of the book. ")
            for c in turn.tool_calls:
                yield ToolCallDelta(c.id, c.name)
                await asyncio.sleep(0.6)
        if name == "interleaved_thinking" and turn.tool_calls:
            for i in range(25):
                await asyncio.sleep(CHUNK_PAUSE)
                yield ReasoningDelta(f"First I need the book, line {i + 1}. ")
            for c in turn.tool_calls:
                # the call shows before the done line, as native Ollama sends it
                yield ToolCallDelta(c.id, c.name)
                await asyncio.sleep(0.5)
        pieces = _pieces(turn.text)
        for piece in pieces:
            await asyncio.sleep(CHUNK_PAUSE if len(pieces) > 12 else 0.1)
            yield piece
        if name == "silent_stream":
            await asyncio.sleep(0.2)  # the last text reaches the page first
            SILENT_UNTIL[0] = time.monotonic() + SILENT_SECONDS
        yield ModelTurn(text=turn.text, tool_calls=turn.tool_calls, finish_reason="stop")


class ProgressBridge(ToolBridge):
    """The real tools, except a wait on :data:`PROGRESS_JOB`: it reports
    progress every second for 4 s, then answers that the job succeeded. A
    tool a script planned (:func:`take_tool_plan`) waits its ``delay`` first
    and fails with its ``fail`` reason instead of running."""

    def __init__(self, inner: ToolBridge) -> None:
        self._inner = inner

    async def tools(self) -> list[ToolInfo]:
        return await self._inner.tools()

    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        plan = take_tool_plan(name)
        if plan is not None:
            if plan.get("delay"):
                await asyncio.sleep(float(plan["delay"]))
            if plan.get("fail"):
                return ToolOutcome(ok=False, error=str(plan["fail"]))
        elif name == "list_portfolios":
            # slow enough that a running tool row can be seen (``full_turn``)
            await asyncio.sleep(SLOW_LIST_SECONDS)
        if name != "wait_for_job" or arguments.get("job_id") != PROGRESS_JOB:
            return await self._inner.call(name, arguments, progress)
        for pct in (0, 25, 50, 75, 100):
            if progress is not None:
                progress({"jobId": PROGRESS_JOB, "pct": pct, "message": f"Trial {pct // 25} of 4"})
            if pct < 100:
                await asyncio.sleep(1.0)
        job = {"id": PROGRESS_JOB, "status": "succeeded", "progress": 1.0}
        return ToolOutcome(ok=True, content={"timed_out": False, "job": job, "result": None})

    async def aclose(self) -> None:
        await self._inner.aclose()


def silent(conversation_id: str | None = None) -> bool:
    """Live frames are held back: for ``conversation_id``, or (with None, for
    heartbeats, which name no chat) while any chat is silent."""
    if time.monotonic() >= SILENT_UNTIL[0]:
        return False
    return conversation_id is None or conversation_id in SILENT_CHATS


def install(assistant: Any) -> None:
    """Put the fake model and the progress bridge in the app module, and
    let ``silent_stream`` hold back live frames and heartbeats."""
    import stonks.app.assistant_chat as chat
    from stonks.assistant.runtime.eventlog import EventLog

    original = assistant.default_bridge
    assistant.default_model = lambda _config, **_kwargs: KeywordChatModel()
    assistant.default_bridge = lambda app, principal: ProgressBridge(original(app, principal))

    publish = EventLog._publish  # pyright: ignore[reportPrivateUsage]
    heartbeat = chat.heartbeat_frame

    def quiet_publish(self: EventLog, conversation_id: str, body: dict[str, Any]) -> None:
        if body.get("name") == "stonks.user_message" and "[[scenario:silent_stream]]" in str(
            body.get("value", "")
        ):
            SILENT_CHATS.add(conversation_id)
        if not silent(conversation_id):
            publish(self, conversation_id, body)

    def quiet_heartbeat(server_time_ms: int) -> str:
        return "" if silent() else heartbeat(server_time_ms)

    EventLog._publish = quiet_publish  # pyright: ignore[reportPrivateUsage]
    chat.heartbeat_frame = quiet_heartbeat


def _pieces(text: str) -> list[str]:
    words = text.split(" ")
    return [w if i == 0 else f" {w}" for i, w in enumerate(words)]


def long_text(words: int) -> str:
    """Markdown of about ``words`` words, each paragraph different (the
    repetition guard stops a stream that repeats itself)."""
    out: list[str] = []
    count = 0
    n = 0
    while count < words:
        n += 1
        para = (
            f"Paragraph {n} looks at Alpha Arcs from angle {n * 7}: the close moved "
            f"{n % 9}.{n % 10} percent over {n + 2} sessions, and volume ran near "
            f"{n * 13} thousand shares."
        )
        out.append(para)
        count += len(para.split(" "))
    return "\n\n".join(out)


KITCHEN_SINK = (
    "## Summary\n\nA list:\n\n- one\n- two with `inline code`\n\n"
    "| Ticker | Close | Change | Volume | Notes about the move |\n"
    "|---|---|---|---|---|\n"
    "| AAA.US | 101.20 | 1.2% | 120000 | a very long note that should scroll inside the table "
    "rather than widen the page on a phone |\n\n"
    "```python\nprint('a long line of code that must scroll inside its own block and never "
    "widen the page')\n```\n\n"
    "See [the docs](https://example.com/a/very/long/path/that/should/wrap/nicely)."
)
