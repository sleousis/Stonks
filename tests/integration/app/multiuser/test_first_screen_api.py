"""``GET /api/console/first-screen`` (REQ-API-MOB-1): the ordinary routes'
answers over one connection, each read with the caller's own credential."""

from __future__ import annotations

import functools
import json

import httpx2

from stonks.api.routers import first_screen
from stonks.api.slow_reads import AGE_HEADER
from stonks.app.console_events import TOPICS


def _stream(client, headers, query="") -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    name = "message"
    with client.stream("GET", f"/api/console/first-screen{query}", headers=headers) as resp:
        assert resp.status_code == 200, resp.read()
        assert resp.headers["content-type"].startswith("text/event-stream")
        for line in resp.iter_lines():
            if line.startswith("event:"):
                name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                events.append((name, json.loads(line[len("data:") :])))
    return events


def _book(client, headers) -> str:
    made = client.post("/api/portfolios", json={"name": "Main"}, headers=headers)
    assert made.status_code == 201, made.text
    return made.json()["id"]


def test_each_read_is_the_ordinary_route_for_that_person(client, people, monkeypatch):
    # A cold, busy runner can take the 4 s a read gets, and a late read is
    # skipped. That limit has its own tests, this one compares the answers.
    monkeypatch.setattr(first_screen, "READ_SECONDS", 60.0)
    monkeypatch.setattr(
        first_screen, "answers", functools.partial(first_screen.answers, read_seconds=60.0)
    )
    for who in ("alice", "bob"):
        headers = people[who]["headers"]
        _book(client, headers)
        events = _stream(client, headers)
        assert events[0][0] == "start" and events[-1][0] == "end"
        start = events[0][1]
        assert set(start["versions"]) == set(TOPICS)
        rest = events[1:-1]
        # every path gets exactly one outcome
        assert sorted(d["path"] for _, d in rest) == sorted(start["paths"])
        reads = {d["path"]: d["body"] for n, d in rest if n == "read"}
        # the update banner is null most of the time, and that is an answer too
        assert reads["/api/deploys/banner"] is None
        for path in ("/api/auth/me", "/api/portfolios?limit=500&offset=0", "/api/portfolio"):
            assert reads[path] == client.get(path, headers=headers).json(), path
        # a skipped path is one the route itself does not answer with a 200
        for path in (d["path"] for n, d in rest if n == "skip"):
            assert client.get(path, headers=headers).status_code != 200, path


def test_another_persons_portfolio_stays_hidden(client, people):
    bobs = _book(client, people["bob"]["headers"])
    events = _stream(client, people["alice"]["headers"], f"?portfolio_id={bobs}")
    kinds = {d["path"].split("?")[0]: n for n, d in events if d.get("path")}
    assert kinds["/api/portfolio"] == kinds["/api/pnl"] == "skip"
    assert bobs not in json.dumps([d.get("body") for _, d in events])


def test_it_needs_a_credential(client):
    assert client.get("/api/console/first-screen").status_code == 401


def test_an_older_answer_is_left_to_the_console(client, people, monkeypatch):
    """The stream cannot carry the age of a slow read's last known answer, so
    that path is skipped and never shown as fresh."""
    path = "/api/watchlists?limit=500&offset=0"
    send = httpx2.ASGITransport.handle_async_request

    async def aged(self, request):
        answer = await send(self, request)
        if request.url.path == "/api/watchlists":
            answer.headers[AGE_HEADER] = "90"
        return answer

    monkeypatch.setattr(httpx2.ASGITransport, "handle_async_request", aged)
    events = _stream(client, people["alice"]["headers"])
    kinds = {d["path"]: name for name, d in events if d.get("path")}
    assert kinds[path] == "skip" and kinds["/api/auth/me"] == "read"
