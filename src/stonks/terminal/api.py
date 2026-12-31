"""The running app, as the terminal commands see it.

:class:`ChatApi` is the shared guarded client (:class:`stonks.mcp.client.ApiClient`:
the token goes to a loopback address or over https only) with the chat
routes and the event stream. It says an error as one plain sentence, and
writes no log line, because stdout and stderr belong to the person here.

The stream reconnects by itself and goes on after the last event it saw, so
a dropped connection or a restart of the app loses nothing.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncGenerator, AsyncIterable, Callable, Mapping
from contextlib import aclosing
from typing import Any, Self
from uuid import uuid4

import httpx2

from stonks.logging import REQUEST_ID_HEADER, new_run_id
from stonks.mcp.client import ApiClient, ApiError, ApiUnavailableError, segment
from stonks.terminal.clean import clean, clean_line

__all__ = ["MAX_MESSAGE", "ApiError", "ApiUnavailableError", "ChatApi", "new_message_id"]

BASE = "/api/assistant"
CHATS = f"{BASE}/conversations"

#: The longest message the app takes (``MessageSend.text``).
MAX_MESSAGE = 8000
#: A heartbeat comes every 15 s, so a stream this quiet is a dead one.
_SILENCE_SECONDS = 45.0
_MAX_PAUSE = 5.0
#: Answers that pass by themselves: a busy or starting app, and the stream
#: we just lost still counted against the limit of open ones.
_PASSING = frozenset({429, 500, 502, 503, 504})


def new_message_id() -> str:
    """The id that keeps a message sent twice from being two messages."""
    return str(uuid4())


async def frames(chunks: AsyncIterable[bytes]) -> AsyncGenerator[dict[str, Any], None]:
    """The events of a server-sent stream. A frame that is not a JSON object
    is skipped."""
    buffer, data = b"", list[bytes]()
    async for chunk in chunks:
        *lines, buffer = (buffer + chunk).split(b"\n")
        for raw in lines:
            line = raw.removesuffix(b"\r")
            if line.startswith(b"data:"):
                data.append(line[5:].removeprefix(b" "))
            elif not line and data:
                body, data = b"\n".join(data), []
                try:
                    event = json.loads(body)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    yield event


class ChatApi(ApiClient):
    def __init__(
        self,
        base_url: str,
        *,
        token: str | None,
        timeout: float = 30.0,
        pause: float = 0.5,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(base_url, token=token, timeout=timeout, transport=transport)
        self._stream_timeout = httpx2.Timeout(timeout, read=_SILENCE_SECONDS)
        self._pause = pause
        self._lost = f"The connection to Stonks at {self.base_url} was lost. Try again."

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    # ---- asking -----------------------------------------------------------------------

    async def _response(self, method: str, path: str, **kwargs: Any) -> httpx2.Response:
        headers = {REQUEST_ID_HEADER: new_run_id("cli")}
        try:
            resp = await self._http.request(method, path, headers=headers, **kwargs)
        except httpx2.TimeoutException:
            raise ApiUnavailableError(
                f"Stonks at {self.base_url} did not answer in time. Try again in a moment."
            ) from None
        except httpx2.ConnectError:
            raise ApiUnavailableError(
                f"Stonks is not running at {self.base_url}. Start it with `stonks serve`."
            ) from None
        except httpx2.TransportError:
            raise ApiUnavailableError(self._lost) from None
        if resp.status_code >= 400:
            raise self._refusal(resp)
        return resp

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        resp = await self._response(method, path, **kwargs)
        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError:
            raise ApiError(f"{self.base_url} did not answer like Stonks does.") from None

    def _refusal(self, resp: httpx2.Response) -> ApiError:
        """The app's own sentence. ``detail`` first, it says what to do."""
        try:
            body = resp.json()
        except ValueError:
            body = None
        body = body if isinstance(body, Mapping) else {}
        status, code = resp.status_code, body.get("code")
        if status == 401:
            text = (
                "Stonks did not accept the token in STONKS_CLI_TOKEN."
                f" Make a new one at {self.base_url}/profile"
            )
        else:
            text = clean_line(body.get("detail") or body.get("title") or "", 300)
            text = text or f"Stonks answered with error {status}."
        return ApiError(self.redact(text), status=status, code=code if code else None)

    # ---- what the app offers ----------------------------------------------------------

    async def status(self) -> dict[str, Any]:
        return await self.get(f"{BASE}/status")

    async def models(self) -> list[dict[str, Any]]:
        return (await self.get(f"{BASE}/model"))["models"]

    async def skills(self) -> list[dict[str, Any]]:
        return await self.get(f"{BASE}/skills")

    async def sent_before(self, limit: int = 100) -> list[str]:
        """Your own last messages, newest first."""
        page = await self.get(f"{BASE}/prompt-history", {"limit": limit})
        return [clean(i["text"]) for i in page["items"]]

    # ---- chats ------------------------------------------------------------------------

    async def chats(self, words: str = "", limit: int = 15) -> list[dict[str, Any]]:
        return (await self.get(CHATS, {"q": words or None, "limit": limit}))["items"]

    async def search(self, words: str) -> list[dict[str, Any]]:
        return (await self.get(f"{BASE}/search", {"q": words}))["items"]

    async def create(self, **choices: Any) -> dict[str, Any]:
        return await self.post(CHATS, {k: v for k, v in choices.items() if v is not None})

    async def open(self, chat: str, limit: int = 40) -> dict[str, Any]:
        return await self.get(f"{CHATS}/{segment(chat)}", {"limit": limit})

    async def change(self, chat: str, **values: Any) -> dict[str, Any]:
        return await self.patch(f"{CHATS}/{segment(chat)}", values)

    async def discard(self, chat: str) -> None:
        """Move a chat to Recently deleted."""
        await self.delete(f"{CHATS}/{segment(chat)}")

    async def seen(self, chat: str, seq: int) -> None:
        await self.put(f"{CHATS}/{segment(chat)}/seen", {"seq": seq})

    async def export(self, chat: str, kind: str) -> str:
        """The chat as a file: ``md`` or ``json``."""
        path = f"{CHATS}/{segment(chat)}/export"
        return clean((await self._response("GET", path, params={"format": kind})).text)

    # ---- messages and turns -----------------------------------------------------------

    async def send(self, chat: str, text: str, message_id: str) -> dict[str, Any]:
        """Send a message. While a turn runs the app queues it. A reply that
        is lost says nothing about the message, so it goes once more: with the
        same ``message_id`` the app never takes it twice."""
        path = f"{CHATS}/{segment(chat)}/messages"
        body = {"clientMessageId": message_id, "text": text}
        try:
            return await self.post(path, body)
        except ApiUnavailableError:
            await asyncio.sleep(self._pause)
            return await self.post(path, body)

    async def stop(self, turn: str) -> None:
        await self.post(f"{BASE}/turns/{segment(turn)}/stop")

    async def choose(self, turn: str, card: str, choice: str) -> None:
        """Answer a question with one of its choices."""
        await self._resume(turn, card, "accept", {"choice": choice})

    async def say_no(self, turn: str, card: str, *, question: bool) -> None:
        """Turn a card down. Saying yes happens in the console only."""
        await self._resume(turn, card, "decline" if question else "cancel", None)

    async def _resume(self, turn: str, card: str, decision: str, answer: Any) -> None:
        body = {"interruptId": card, "decision": decision, "answer": answer}
        await self.post(f"{BASE}/turns/{segment(turn)}/resume", body)

    async def take_back(self, chat: str) -> list[str]:
        """Take every waiting message out of the queue, in order."""
        items = await self.post(f"{CHATS}/{segment(chat)}/queue/return")
        return [clean(i["text"]) for i in items]

    async def withdraw(self, chat: str, item: str) -> None:
        """Take one waiting message out of the queue."""
        await self.delete(f"{CHATS}/{segment(chat)}/queue/{segment(item)}")

    async def send_waiting(self, chat: str) -> None:
        """Start a queue that a stop or an error holds."""
        await self.post(f"{CHATS}/{segment(chat)}/queue/release")

    # ---- the event stream -------------------------------------------------------------

    async def events(
        self,
        chat: str,
        after: int,
        *,
        lost: Callable[[bool], None] = lambda _: None,
        patience: float | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Every event after ``after``, over as many connections as it takes.

        ``lost`` hears when the connection breaks and when it is back. With
        ``patience`` it gives up after that many seconds without one. A
        ``stonks.reset`` is the last event: open the chat again."""
        path = f"{CHATS}/{segment(chat)}/events"
        pause, since = self._pause, None
        while True:
            problem: ApiError = ApiUnavailableError(self._lost)
            try:
                async with self._http.stream(
                    "GET",
                    path,
                    params={"after": after},
                    headers={REQUEST_ID_HEADER: new_run_id("cli")},
                    timeout=self._stream_timeout,
                ) as resp:
                    if resp.status_code >= 400:
                        await resp.aread()
                        problem = self._refusal(resp)
                        if resp.status_code not in _PASSING:
                            raise problem
                    else:
                        async with aclosing(frames(resp.aiter_bytes())) as events:
                            async for event in events:
                                if since is not None:
                                    pause, since = self._pause, None
                                    lost(False)
                                after = max(after, int(event.get("seq") or 0))
                                yield event
                                if event.get("name") == "stonks.reset":
                                    return
            except (httpx2.TransportError, httpx2.TimeoutException):
                pass
            if since is None:
                since = time.monotonic()
                lost(True)
            elif patience is not None and time.monotonic() - since >= patience:
                raise problem
            await asyncio.sleep(pause)
            pause = min(pause * 2, _MAX_PAUSE)
