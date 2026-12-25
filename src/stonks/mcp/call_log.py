"""One log line per MCP tool call (REQ-API-MCP-25).

Every way in ends at :meth:`MCPServer.call_tool` (stdio, the remote server
and the in-app assistant), so the line is written there: tool, user,
duration and outcome. Argument names, values and error texts stay out,
since any of them may carry a secret. The API's own request lines
(``api.request``) still cover what the call did there.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Literal

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

from stonks.logging import get_logger

_log = get_logger("stonks.mcp.calls")

#: ``error``: the tool said no. ``crashed``: a bug. ``refused``: the token's
#: tool groups leave the tool out. ``cancelled``: the client stopped waiting.
Outcome = Literal["ok", "error", "crashed", "refused", "cancelled"]
#: The user id behind the current call, when known.
Caller = Callable[[], str | None]


def log_tool_call(
    tool: str, *, user_id: str | None, outcome: Outcome, seconds: float = 0.0
) -> None:
    write = _log.info if outcome in ("ok", "cancelled") else _log.warning
    write(
        "mcp.tool_call",
        tool=tool,
        user_id=user_id,
        duration_ms=round(seconds * 1000, 1),
        outcome=outcome,
    )


class LoggedMCPServer(MCPServer):
    """An :class:`MCPServer` that logs each tool call once. ``caller`` says
    whose call it is."""

    def __init__(self, *args: Any, caller: Caller | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._caller = caller

    def known_tool(self, name: str) -> str:
        """``name``, or ``unknown``: a made-up name is the client's own text."""
        return name if self._tool_manager.get_tool(name) is not None else "unknown"

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        started = time.perf_counter()
        outcome: Outcome = "crashed"
        try:
            result = await super().call_tool(name, arguments, context)
            outcome = "error" if getattr(result, "is_error", False) else "ok"
            return result
        except UnexpectedToolError:
            raise
        except ToolError:
            outcome = "error"
            raise
        except anyio.get_cancelled_exc_class():
            outcome = "cancelled"
            raise
        finally:
            log_tool_call(
                self.known_tool(name),
                user_id=self._caller() if self._caller is not None else None,
                outcome=outcome,
                seconds=time.perf_counter() - started,
            )
