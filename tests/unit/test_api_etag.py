"""Entity tags on reads and writes.

- REQ-API-MOB-3: a JSON read carries an ``ETag``, and ``If-None-Match``
  with that tag answers 304 with no body.
- REQ-API-WRITE-3: a write with a stale ``If-Match`` answers 412.
"""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import FastAPI, Response
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel

from stonks.api.errors import install_error_handlers
from stonks.api.etag import ConditionalGetMiddleware, Preconditions, PreconditionsDep, etag_of


class Thing(BaseModel):
    name: str
    size: int


STORE = {"name": "one", "size": 1}


def _app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/api/thing")
    def get_thing(tags: PreconditionsDep) -> Thing:
        return tags.tag(Thing(**STORE))

    @app.get("/api/plain")
    def plain() -> dict[str, int]:
        return {"a": 1}

    @app.get("/api/secret")
    def secret(response: Response) -> dict[str, int]:
        response.headers["Cache-Control"] = "no-store"
        return {"a": 1}

    @app.get("/api/missing")
    def missing(response: Response) -> dict[str, str]:
        response.status_code = 404
        return {"code": "not_found"}

    @app.get("/api/download")
    def download() -> StreamingResponse:
        def rows() -> Iterator[bytes]:
            yield b'{"a":'
            yield b"1}"

        return StreamingResponse(
            rows(),
            media_type="application/json",
            headers={"Content-Disposition": "attachment; filename=a.json"},
        )

    @app.put("/api/thing")
    def put_thing(body: Thing, tags: PreconditionsDep) -> Thing:
        tags.check(lambda: Thing(**STORE))
        STORE.update(body.model_dump())
        return tags.tag(Thing(**STORE))

    @app.post("/api/echo")
    def echo() -> dict[str, int]:
        return {"a": 1}

    app.add_middleware(ConditionalGetMiddleware)
    return app


def _client() -> TestClient:
    STORE.update(name="one", size=1)
    return TestClient(_app())


# ---- REQ-API-MOB-3: 304 for an unchanged read ------------------------------------


def test_a_json_read_carries_an_etag_and_revalidates_each_time() -> None:
    resp = _client().get("/api/plain")
    assert resp.status_code == 200
    assert resp.headers["ETag"].startswith('"') and resp.headers["ETag"].endswith('"')
    assert resp.headers["Cache-Control"] == "private, no-cache"


def test_the_same_tag_answers_304_with_no_body() -> None:
    client = _client()
    tag = client.get("/api/plain").headers["ETag"]
    again = client.get("/api/plain", headers={"If-None-Match": tag})
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["ETag"] == tag
    assert "content-length" not in again.headers or again.headers["content-length"] == "0"


def test_a_weak_tag_or_a_list_also_matches() -> None:
    client = _client()
    tag = client.get("/api/plain").headers["ETag"]
    assert client.get("/api/plain", headers={"If-None-Match": f"W/{tag}"}).status_code == 304
    listed = f'"other", {tag}'
    assert client.get("/api/plain", headers={"If-None-Match": listed}).status_code == 304
    assert client.get("/api/plain", headers={"If-None-Match": "*"}).status_code == 304


def test_changed_data_answers_200_with_the_new_tag() -> None:
    client = _client()
    old = client.get("/api/thing").headers["ETag"]
    STORE["size"] = 2
    resp = client.get("/api/thing", headers={"If-None-Match": old})
    assert resp.status_code == 200
    assert resp.json()["size"] == 2
    assert resp.headers["ETag"] != old


def test_a_route_tag_is_kept_and_matches() -> None:
    client = _client()
    resp = client.get("/api/thing")
    assert resp.headers["ETag"] == etag_of(Thing(name="one", size=1))
    again = client.get("/api/thing", headers={"If-None-Match": resp.headers["ETag"]})
    assert again.status_code == 304


def test_no_store_errors_downloads_and_writes_get_no_tag() -> None:
    client = _client()
    assert "ETag" not in client.get("/api/secret").headers
    assert "ETag" not in client.get("/api/missing").headers
    download = client.get("/api/download")
    assert download.content == b'{"a":1}' and "ETag" not in download.headers
    assert "ETag" not in client.post("/api/echo").headers


def test_the_tag_ignores_key_order() -> None:
    assert etag_of({"a": 1, "b": 2}) == etag_of({"b": 2, "a": 1})
    assert etag_of(Thing(name="a", size=1)) != etag_of(Thing(name="a", size=2))


# ---- REQ-API-WRITE-3: If-Match and 412 -------------------------------------------


def test_a_write_with_the_current_tag_goes_through_and_returns_the_new_tag() -> None:
    client = _client()
    tag = client.get("/api/thing").headers["ETag"]
    resp = client.put("/api/thing", json={"name": "two", "size": 2}, headers={"If-Match": tag})
    assert resp.status_code == 200, resp.text
    assert resp.headers["ETag"] == etag_of(Thing(name="two", size=2))


def test_a_write_with_a_stale_tag_answers_412() -> None:
    client = _client()
    tag = client.get("/api/thing").headers["ETag"]
    client.put("/api/thing", json={"name": "two", "size": 2})
    stale = client.put("/api/thing", json={"name": "three", "size": 3}, headers={"If-Match": tag})
    assert stale.status_code == 412
    assert stale.json()["code"] == "precondition_failed"
    assert STORE["name"] == "two"


def test_a_write_without_if_match_or_with_a_star_goes_through() -> None:
    client = _client()
    assert client.put("/api/thing", json={"name": "a", "size": 1}).status_code == 200
    star = client.put("/api/thing", json={"name": "b", "size": 1}, headers={"If-Match": "*"})
    assert star.status_code == 200


def test_preconditions_read_the_current_state_only_when_asked() -> None:
    calls: list[int] = []

    class _Request:
        headers: dict[str, str] = {}

    tags = Preconditions(_Request(), Response())  # type: ignore[arg-type]
    tags.check(lambda: calls.append(1))
    assert calls == []
