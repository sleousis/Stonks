"""Every client of the Stonks API says why a request was refused in the
same words, and ties its log to the API's (hermetic, MockTransport)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest

from stonks.api_http import problem_code, problem_text, token_may_go_to
from stonks.autodeploy.app_client import AppClient, AppUnavailable
from stonks.autodeploy.http import HttpResponse
from stonks.lab.offload.api_client import LabWorkerApiClient, LabWorkerApiError
from stonks.mcp.client import ApiClient, ApiError
from stonks.mcp.remote.api import RemoteApiClient
from stonks.scheduling.api_client import SchedulerApiClient, SchedulerApiError

BASE = "http://127.0.0.1:8000"
TOKEN = "s3cret-token-value"
TWO_FIELDS = {
    "title": "Invalid request",
    "status": 422,
    "detail": "validation failed",
    "code": "validation_error",
    "errors": [
        {"loc": ["body", "since"], "msg": "Input should be a valid date", "type": "date"},
        {"loc": ["body", "tickers", 0], "msg": f"too long: {TOKEN}", "type": "string"},
    ],
}

Handler = Callable[[httpx2.Request], httpx2.Response]


def _scheduler(handler: Handler) -> None:
    client = SchedulerApiClient(BASE, token=TOKEN, transport=httpx2.MockTransport(handler))
    client.post("/api/ticks", {})


def _lab_worker(handler: Handler) -> None:
    http = httpx2.Client(base_url=BASE, transport=httpx2.MockTransport(handler))
    LabWorkerApiClient(BASE, token=TOKEN, http=http).claim("w1")


def _lab_worker_snapshot(handler: Handler) -> None:
    http = httpx2.Client(base_url=BASE, transport=httpx2.MockTransport(handler))
    with LabWorkerApiClient(BASE, token=TOKEN, http=http).snapshot("s1") as chunks:
        list(chunks)


def _mcp(handler: Handler) -> None:
    client = ApiClient(BASE, token=TOKEN, transport=httpx2.MockTransport(handler))
    asyncio.run(client.post("/api/ticks", {}))


def _remote_mcp(handler: Handler) -> None:
    client = RemoteApiClient(BASE, lambda: TOKEN, transport=httpx2.MockTransport(handler))
    asyncio.run(client.post("/api/ticks", {}))


APP_CLIENTS = [_scheduler, _lab_worker, _lab_worker_snapshot, _mcp, _remote_mcp]


@pytest.mark.parametrize("call", APP_CLIENTS)
def test_a_refused_request_names_every_field_that_was_wrong(call):
    with pytest.raises((SchedulerApiError, LabWorkerApiError, ApiError)) as err:
        call(lambda request: httpx2.Response(422, json=TWO_FIELDS))
    text = str(err.value)
    assert "Invalid request (422): validation failed" in text
    assert "body.since: Input should be a valid date" in text
    assert "body.tickers.0: too long: ***" in text
    assert TOKEN not in text


def test_the_deployer_names_the_fields_too():
    class Http:
        def request(self, *args: Any, **kwargs: Any) -> HttpResponse:
            return HttpResponse(422, json.dumps(TWO_FIELDS).encode())

    with pytest.raises(AppUnavailable, match=r"body\.since: Input should be a valid date"):
        AppClient(Http(), BASE, TOKEN).drain_exit()


@pytest.mark.parametrize("call", APP_CLIENTS)
def test_every_request_carries_an_id_and_a_failure_logs_it(call, capsys):
    sent: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        sent.append(request.headers["x-request-id"])
        return httpx2.Response(404, json={"title": "Not Found"})

    for _ in range(2):
        with pytest.raises((SchedulerApiError, LabWorkerApiError, ApiError)):
            call(handler)
    assert len(set(sent)) == 2
    out = capsys.readouterr()
    assert all(i in out.out + out.err for i in sent)


def _text(body: Any, status: int = 422) -> str:
    return problem_text(httpx2.Response(status, json=body))


def test_a_field_the_service_refused_is_named_once():
    named = {"title": "Bad", "detail": "no", "errors": [{"field": "name", "message": "taken"}]}
    assert _text(named) == "Bad (422): no [name: taken]"
    # the detail already says it, or the entry has no words of its own
    same = {"title": "Bad", "detail": "taken", "errors": [{"field": "name", "message": "taken"}]}
    assert _text(same) == "Bad (422): taken"
    quota = {"title": "Bad", "detail": "used up", "errors": [{"field": "chat", "used": 3}]}
    assert _text(quota) == "Bad (422): used up"


def test_a_long_answer_is_cut_and_says_how_much_is_missing():
    errors = [{"loc": ["body", i], "msg": "x" * 900} for i in range(13)]
    text = _text({"title": "Bad", "detail": "d" * 900, "errors": errors})
    assert len(text) < 4_000
    assert text.endswith("; and 3 more]")


def test_an_answer_that_is_no_problem_document_is_not_echoed():
    page = httpx2.Response(502, text="<html>secret</html>")
    assert problem_text(page) == "API error 502 (non-JSON response)"
    assert problem_code(page) is None
    assert problem_code(httpx2.Response(503, json={"code": "lake_busy"})) == "lake_busy"


def test_a_token_goes_only_over_https_to_this_computer_or_a_listed_host():
    assert token_may_go_to("https://stonks.example.com")
    assert token_may_go_to("http://localhost:8000") and token_may_go_to("http://[::1]:8000")
    assert not token_may_go_to("http://API:8000")
    assert token_may_go_to("http://API:8000", ["api"])
