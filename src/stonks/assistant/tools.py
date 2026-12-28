"""The assistant's tools: the existing MCP tools, run in process as the
signed-in user (roadmap 20.4).

:class:`McpToolBridge` builds the same MCP server ``stonks mcp`` runs
(:func:`stonks.mcp.server.build_server`), but its :class:`ApiClient` talks
to the running FastAPI app through an in-process ASGI transport instead of
the network. A small wrapper puts the caller's principal on each request's
state (``scope["state"]["principal"]``), which
:func:`stonks.api.deps._resolve` uses as the request's principal. Only code
in this process can do that: no header or cookie sets it.

The principal is the signed-in user with the same role and scopes, but
``via="assistant"`` and no fresh second factor. So every route checks the
same permission and ownership as in the web app, and step-up routes answer
``step_up_required``: those actions stay in the web app.
"""

from __future__ import annotations

import hashlib
import json
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass, replace
from typing import Any

import httpx2

from stonks.assistant import catalog
from stonks.assistant.model import ToolSpec
from stonks.auth.principal import Principal

#: Sent as the bearer so the MCP client's write methods run. The principal
#: on the request state wins, so this string authenticates nothing.
IN_PROCESS_TOKEN = "assistant-in-process"
IN_PROCESS_URL = "http://127.0.0.1"

STEP_UP_MESSAGE = (
    "This action needs a fresh second factor, so the assistant cannot do it. "
    "Do it in the Stonks web app while signed in."
)
FORBIDDEN_MESSAGE = "You are not allowed to do this: your role or access does not permit it."

HELD_BACK_REASON = (
    "registering a strategy and fetching market data are done by a person in the Stonks web app."
)

#: Arguments the server alone sets: only the person confirms, and a draft's
#: retry key names one call, so a key the model repeats never brings back an
#: older draft.
SERVER_ARGUMENTS: frozenset[str] = frozenset({"confirm", "retry_key"})


def draft_retry_key(*parts: object) -> str:
    """The retry key of one ``draft_order`` call. Name the message that asked
    as well as the call: some model servers number calls from zero in every
    answer, so a call id alone repeats."""
    return "chat-" + hashlib.sha256(json.dumps([str(p) for p in parts]).encode()).hexdigest()[:40]


@dataclass(frozen=True)
class ToolInfo:
    name: str
    description: str
    parameters: dict[str, Any]
    #: readOnlyHint: runs without asking the person.
    read_only: bool
    destructive: bool
    #: The tool takes ``confirm`` (a guarded write that previews without it).
    takes_confirm: bool
    #: The MCP toolset (tool module) it belongs to, when known.
    group: str | None = None

    def spec(self) -> ToolSpec:
        """What the model sees, without :data:`SERVER_ARGUMENTS`. Hidden too
        are the arguments that register a strategy or load data
        (:data:`stonks.assistant.catalog.HELD_BACK_ARGUMENTS`)."""
        params = dict(self.parameters)
        props = dict(params.get("properties") or {})
        held_back = catalog.HELD_BACK_ARGUMENTS & set(props)
        hidden = held_back | (SERVER_ARGUMENTS & set(props))
        if hidden:
            params["properties"] = {k: v for k, v in props.items() if k not in hidden}
            if "required" in params:
                params["required"] = [r for r in params["required"] or [] if r not in hidden]
        description = self.description
        if held_back:
            names = ", ".join(sorted(held_back))
            description += f"\n\nIn this chat {names} cannot be used: {HELD_BACK_REASON}"
        return ToolSpec(self.name, description, params)


#: A tool's progress for the chat: ``{"message"?, "pct"?, "jobId"?}``.
Progress = Callable[[dict[str, Any]], None]
#: Seconds between job reads while a job-backed tool waits.
JOB_POLL_SECONDS = 1.0
#: Tools that wait on a job, and the argument naming it.
JOB_WAITERS: dict[str, str] = {"wait_for_job": "job_id"}


@dataclass(frozen=True)
class ToolOutcome:
    ok: bool
    content: Any = None
    error: str | None = None


class ToolBridge(ABC):
    """The tools an assistant turn may call."""

    @abstractmethod
    async def tools(self) -> list[ToolInfo]: ...

    @abstractmethod
    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        """Run one tool. ``progress``, when given, hears about a long
        tool's progress (a job's message and percent)."""

    async def aclose(self) -> None:  # noqa: B027 - optional hook
        """Release resources."""

    def use_principal(self, principal: Principal) -> None:  # noqa: B027 - optional hook
        """Act as ``principal`` from the next call on: a role the person
        lost while a turn runs applies at its next tool call (CHAT-SAFE-10)."""


def assistant_principal(principal: Principal) -> Principal:
    """The signed-in user as the assistant acts: same role and scopes, no
    fresh second factor, ``via="assistant"``."""
    return replace(principal, mfa_fresh=False, via="assistant", credential_id=None)


class _AsPrincipal:
    """ASGI wrapper that sets the request's principal (in process only)."""

    def __init__(self, app: Any, principal: Principal) -> None:
        self._app = app
        #: Read on every request, so a role change applies at the next call.
        self.principal = principal

    async def __call__(self, scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            state = dict(scope.get("state") or {})
            state["principal"] = self.principal
            scope = {**scope, "state": state}
        await self._app(scope, receive, send)


#: " (404)" after an API error title: the person needs the words, not the code.
_STATUS_CODE = re.compile(r" \([1-5]\d\d\)(?=:|$)")
#: The fairness caps' refusals (``lab_queue_full``, ``heavy_queue_full``).
_QUEUE_FULL = re.compile(
    r"(?:Too Many Requests: )?(you already have (\d+) (?:lab|data or export) jobs waiting or running.*)",
    re.DOTALL,
)
QUEUED_BEHIND = "Queued behind {n} jobs, so this was not started."


def friendly_error(text: str) -> str:
    """A tool error the person can act on. Step-up and permission refusals
    point to the web app, and the MCP-specific token hints go away."""
    if "fresh second factor" in text or "step_up_required" in text:
        return STEP_UP_MESSAGE
    if "(403)" in text:
        return FORBIDDEN_MESSAGE
    text = text.strip()
    if text.startswith("Error executing tool "):
        # "Error executing tool get_portfolio: Not found (404): ..." names the
        # tool and the HTTP code; the row already names the tool in words.
        text = text.removeprefix("Error executing tool ")
        name, sep, rest = text.partition(": ")
        if sep and name.isidentifier():
            text = rest
    text = _STATUS_CODE.sub("", text).strip()
    full = _QUEUE_FULL.search(text)
    if full is not None:
        # a full queue starts no other heavy process: it says how many wait (CHAT-TOOL-19)
        rest = full.group(1)
        return f"{QUEUED_BEHIND.format(n=full.group(2))} {rest[:1].upper()}{rest[1:]}"
    return text


def _decode(result: Any) -> Any:
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return structured
    texts = [getattr(c, "text", "") for c in getattr(result, "content", []) or []]
    text = "\n".join(t for t in texts if t)
    try:
        return json.loads(text)
    except ValueError:
        return text


class McpToolBridge(ToolBridge):
    """The MCP tools over the in-process API, as ``principal``."""

    def __init__(self, app: Any, principal: Principal, *, timeout: float = 120.0) -> None:
        from stonks.mcp.client import ApiClient

        self._as = _AsPrincipal(app, assistant_principal(principal))
        transport = httpx2.ASGITransport(app=self._as)
        self._api = ApiClient(
            IN_PROCESS_URL, token=IN_PROCESS_TOKEN, timeout=timeout, transport=transport
        )
        self._max_wait = min(timeout, 60.0)
        self._toolsets = principal.toolsets
        self._user_id = principal.user_id
        self._server_obj: Any = None

    @property
    def _server(self) -> Any:
        """The MCP server that runs calls, built on the first call only."""
        if self._server_obj is None:
            from stonks.mcp.server import build_server

            user_id = self._user_id
            # a token limited to some MCP toolsets keeps the same limit here (23.8)
            self._server_obj = build_server(
                self._api,
                max_wait_seconds=self._max_wait,
                toolsets=self._toolsets,
                caller=lambda: user_id,
            )
        return self._server_obj

    def use_principal(self, principal: Principal) -> None:
        self._as.principal = assistant_principal(principal)

    async def tools(self) -> list[ToolInfo]:
        """The shared tool list (CHAT-MCP-6), cut to the token's toolsets."""
        import anyio.to_thread

        from stonks.assistant.tool_index import tool_index

        # the first build takes a moment: off the event loop, so nothing stalls
        index = await anyio.to_thread.run_sync(tool_index, self._max_wait)
        return index.for_toolsets(self._toolsets)

    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        refused = catalog.refused_argument(arguments)
        if refused is not None:
            return ToolOutcome(ok=False, error=f"{refused} is not for the chat: {HELD_BACK_REASON}")
        job_arg = JOB_WAITERS.get(name)
        job_id = arguments.get(job_arg) if job_arg else None
        if progress is None or not job_id:
            return await self._call(name, arguments)
        import anyio

        outcome: list[ToolOutcome] = []
        async with anyio.create_task_group() as tg:

            async def run() -> None:
                outcome.append(await self._call(name, arguments))
                tg.cancel_scope.cancel()

            tg.start_soon(run)
            tg.start_soon(self._watch_job, str(job_id), progress)
        return outcome[0]

    async def _watch_job(self, job_id: str, progress: Progress) -> None:
        """Read the job every second and report each change (the chat
        throttles what it shows)."""
        import anyio

        from stonks.mcp.tools.common import seg

        last: tuple[Any, Any] | None = None
        while True:
            try:
                job = await self._api.get(f"/api/jobs/{seg(job_id)}")
            except Exception:  # a failed read only skips this report
                job = None
            if isinstance(job, dict):
                raw = job.get("progress")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                pct = round(float(raw) * 100) if isinstance(raw, (int, float)) else None
                message = job.get("message")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                if (pct, message) != last:
                    last = (pct, message)
                    update: dict[str, Any] = {"jobId": job_id}
                    if pct is not None:
                        update["pct"] = pct
                    if message:
                        update["message"] = str(message)  # pyright: ignore[reportUnknownArgumentType]
                    progress(update)
            await anyio.sleep(JOB_POLL_SECONDS)

    async def _call(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        from mcp.server.mcpserver.exceptions import ToolError

        try:
            result = await self._server.call_tool(name, arguments)
        except ToolError as exc:
            return ToolOutcome(ok=False, error=friendly_error(str(exc)))
        except Exception as exc:  # a tool crashed: report, never raise into the loop
            return ToolOutcome(ok=False, error=f"the tool failed ({type(exc).__name__})")
        if getattr(result, "is_error", False):
            return ToolOutcome(ok=False, error=friendly_error(str(_decode(result))))
        return ToolOutcome(ok=True, content=_decode(result))

    async def aclose(self) -> None:
        await self._api.aclose()
