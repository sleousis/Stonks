"""Contract rules over every route. They walk the checked-in contract
(``web/openapi.json``, kept current by ``test_openapi_contract.py``) and the
app's response models, so a new route that breaks a rule fails here.

- REQ-API-CORE-9: field and parameter names are snake_case domain terms.
- REQ-API-CORE-13: every response time is written with its UTC offset.
- REQ-API-CORE-18: every read built from lake data says how fresh it is.
- REQ-API-LIST-5: every read of revisable data takes ``as_of``.
"""

from __future__ import annotations

import json
import re
import typing
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.routing import APIRoute
from pydantic import AfterValidator, BaseModel, WrapSerializer

from stonks.app.serialize import UtcDatetime, UtcText, as_utc, utc_text

SPEC_PATH = Path(__file__).resolve().parents[2] / "web" / "openapi.json"
SPEC: dict[str, Any] = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
SCHEMAS: dict[str, Any] = SPEC["components"]["schemas"]

SNAKE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")


def _schema(ref_or_schema: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in ref_or_schema:
        ref_or_schema = SCHEMAS[ref_or_schema["$ref"].split("/")[-1]]
    return ref_or_schema


def _response(path: str, method: str = "get") -> dict[str, Any]:
    op = SPEC["paths"][path][method]
    content = op["responses"]["200"]["content"]["application/json"]["schema"]
    return _schema(content)


def _body(path: str, method: str) -> dict[str, Any]:
    op = SPEC["paths"][path][method]
    content = op["requestBody"]["content"]["application/json"]["schema"]
    return _schema(content)


def _query(path: str, method: str = "get") -> set[str]:
    op = SPEC["paths"][path][method]
    return {p["name"] for p in op.get("parameters", []) if p["in"] == "query"}


# ---- REQ-API-CORE-9: snake_case domain names ------------------------------------


def _camel_wire_schemas() -> set[str]:
    """The assistant chat speaks the AG-UI wire shape, which is camelCase
    (``Camel`` in ``app/assistant_views.py``). Every model built on it is
    the one family allowed camelCase names, with the schedule of a task,
    which the assistant's own package defines."""
    import stonks.app.assistant_tasks  # noqa: F401 - its views join the family
    from stonks.app.assistant_views import Camel
    from stonks.assistant.tasks import _Schedule

    out: set[str] = set()
    todo: list[type] = [Camel, _Schedule]
    while todo:
        cls = todo.pop()
        out.add(cls.__name__)
        todo.extend(cls.__subclasses__())
    return out


#: Names a standard outside Stonks fixes, by schema (or path) and name.
FOREIGN_SHAPES = {
    # The browser's PushSubscription.toJSON(), posted as it comes.
    ("PushSubscriptionRequest", "expirationTime"),
    # A filter of the camelCase chat surface (see _camel_wire_schemas).
    ("/api/assistant/prompt-history", "conversationId"),
}

#: Vendor field names a schema must never carry (CLAUDE.md: vendor-agnostic).
VENDOR_NAMES = {"change_p", "home_category", "logo_url", "total_shares", "adjusted_close"}


def test_every_field_name_is_snake_case():
    camel = _camel_wire_schemas()
    bad = sorted(
        f"{name}.{prop}"
        for name, schema in SCHEMAS.items()
        if name not in camel
        for prop in schema.get("properties") or {}
        if not SNAKE.match(prop) and (name, prop) not in FOREIGN_SHAPES
    )
    assert not bad, "camelCase or vendor-shaped field names: " + ", ".join(bad)


def test_every_query_and_path_parameter_is_snake_case():
    bad = sorted(
        f"{method.upper()} {path} {param['name']}"
        for path, ops in SPEC["paths"].items()
        for method, op in ops.items()
        for param in op.get("parameters", [])
        if param["in"] in ("query", "path")
        and not SNAKE.match(param["name"])
        and (path, param["name"]) not in FOREIGN_SHAPES
    )
    assert not bad, "parameters that are not snake_case: " + ", ".join(bad)


def test_no_field_carries_a_vendor_name():
    bad = sorted(
        f"{name}.{prop}"
        for name, schema in SCHEMAS.items()
        for prop in schema.get("properties") or {}
        if prop in VENDOR_NAMES
    )
    assert not bad, "vendor field names: " + ", ".join(bad)


def test_the_camel_family_is_only_the_assistant_chat():
    """The exception stays where it is: no camelCase model serves a route
    outside the assistant."""
    camel = _camel_wire_schemas()
    outside = set()
    for path, ops in SPEC["paths"].items():
        if path.startswith("/api/assistant/"):
            continue
        found: set[str] = set()
        _refs(ops, found)
        outside |= {name for name in _closure(found) if name in camel}
    assert not outside, f"camelCase models outside the assistant: {sorted(outside)}"


def _refs(node: Any, acc: set[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref":
                acc.add(value.split("/")[-1])
            else:
                _refs(value, acc)
    elif isinstance(node, list):
        for value in node:
            _refs(value, acc)


def _closure(names: set[str]) -> set[str]:
    seen: set[str] = set()
    todo = list(names)
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        found: set[str] = set()
        _refs(SCHEMAS.get(name, {}), found)
        todo.extend(found)
    return seen


# ---- REQ-API-LIST-5: revisable reads take as_of ---------------------------------

#: Every read of revisable data (P12): where it takes ``as_of``.
REVISABLE_READS: dict[tuple[str, str], str] = {
    # universe and index members
    ("get", "/api/universes/{universe_id}/members"): "query",
    ("get", "/api/market/indices/{index_id}/members"): "query",
    ("get", "/api/market/breadth"): "query",
    # sectors and reference data on the instrument page
    ("get", "/api/market/instruments/{ticker}"): "query",
    # a company's accounts, restated later
    ("get", "/api/market/instruments/{ticker}/statements"): "query",
    # fund holdings
    ("get", "/api/insights/look-through"): "query",
    ("post", "/api/insights/together"): "body",
    # factor values, screens over statements and factors
    ("post", "/api/factors/values"): "body",
    ("post", "/api/factors/values/jobs"): "body",
    ("post", "/api/screener/run"): "body",
    ("post", "/api/screener/jobs"): "body",
    # option chains (quotes are kept by the day they were seen)
    ("get", "/api/options/chains/{underlying}"): "query",
}

#: Path words that name revisable data. A read with one of them must be
#: listed above, so a new one cannot skip ``as_of``.
REVISABLE_WORDS = {
    "members",
    "holdings",
    "look-through",
    "statements",
    "fundamentals",
    "macro",
    "sectors",
    "values",
    "chains",
}
#: Paths with such a word that are not reads of revisable data.
NOT_REVISABLE = {
    ("get", "/api/statements/flags"),  # the audit's own flags, append only
    # the answer of a job whose request named as_of
    ("get", "/api/factors/values/jobs/{job_id}/result"),
}


@pytest.mark.parametrize(("method", "path"), sorted(REVISABLE_READS))
def test_every_revisable_read_takes_as_of(method: str, path: str):
    where = REVISABLE_READS[(method, path)]
    if where == "query":
        assert "as_of" in _query(path, method), f"{method.upper()} {path} has no as_of"
    else:
        props = _body(path, method).get("properties") or {}
        assert "as_of" in props, f"{method.upper()} {path} body has no as_of"


def test_every_read_of_revisable_data_is_listed():
    unlisted = []
    for path, ops in SPEC["paths"].items():
        words = set(path.strip("/").split("/"))
        if not words & REVISABLE_WORDS:
            continue
        for method in ops:
            key = (method, path)
            reads = method == "get" or key in REVISABLE_READS
            if reads and key not in REVISABLE_READS and key not in NOT_REVISABLE:
                unlisted.append(f"{method.upper()} {path}")
    assert not unlisted, "revisable reads missing from REVISABLE_READS: " + ", ".join(unlisted)


# ---- REQ-API-CORE-18: lake reads say how fresh they are -------------------------

#: Reads built from lake data. Each answer carries ``data_as_of`` (the last
#: bar, rate or statement date used) or ``as_of`` (the day it was read for).
LAKE_READS = {
    "/api/charts/{ticker}",
    "/api/charts/compare",
    "/api/charts/{ticker}/forecast",
    "/api/market/bars",
    "/api/market/breadth",
    "/api/market/instruments/{ticker}",
    "/api/market/indices/{index_id}/members",
    "/api/universes/{universe_id}/members",
    "/api/options/chains/{underlying}",
    "/api/portfolio",
    "/api/insights",
    "/api/insights/look-through",
    "/api/insights/agreement",
    "/api/risk/live",
    "/api/fx/rate",
    "/api/screener/jobs/{job_id}/result",
}
FRESHNESS = {"data_as_of", "as_of"}


@pytest.mark.parametrize("path", sorted(LAKE_READS))
def test_every_lake_read_says_how_fresh_it_is(path: str):
    props = set(_response(path).get("properties") or {})
    assert props & FRESHNESS, f"GET {path} answers no data_as_of or as_of"


# ---- REQ-API-CORE-13: response times carry their UTC offset ---------------------

#: Text fields with one of these names hold a time.
_TIME_NAME = re.compile(r"(_at|^timestamp)$")


def _has_utc_serializer(metadata: list[Any]) -> bool:
    return any(
        isinstance(m, WrapSerializer) and m.func.__name__ in ("_utc_datetime", "_utc_text")
        for m in metadata
    )


def _naive_spots(model: type[BaseModel], seen: set[type], out: list[str]) -> None:
    if model in seen:
        return
    seen.add(model)
    for name, field in model.model_fields.items():
        where = f"{model.__module__}.{model.__qualname__}.{name}"
        _walk(
            field.annotation, list(field.metadata), where, bool(_TIME_NAME.search(name)), seen, out
        )


def _walk(
    tp: Any, metadata: list[Any], where: str, time_name: bool, seen: set[type], out: list[str]
) -> None:
    origin = typing.get_origin(tp)
    if origin is typing.Annotated:
        inner, *meta = typing.get_args(tp)
        _walk(inner, [*metadata, *meta], where, time_name, seen, out)
        return
    if tp is datetime:
        if not _has_utc_serializer(metadata):
            out.append(where)
        return
    if tp is str and time_name:
        if not _has_utc_serializer(metadata):
            out.append(where)
        return
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        _naive_spots(tp, seen, out)
        return
    for arg in typing.get_args(tp):
        _walk(arg, [], where, time_name, seen, out)


def _routes() -> list[APIRoute]:
    from stonks.api.app import create_app
    from stonks.config import Settings

    out: list[APIRoute] = []
    todo = list(create_app(Settings()).routes)
    while todo:
        route = todo.pop()
        if isinstance(route, APIRoute):
            out.append(route)
        elif hasattr(route, "original_router"):
            todo.extend(getattr(route, "original_router").routes)  # noqa: B009 (an _IncludedRouter)
    return out


def _response_models() -> list[Any]:
    return [r.response_model for r in _routes() if r.response_model is not None]


def test_every_response_time_is_written_with_its_utc_offset():
    seen: set[type] = set()
    spots: list[str] = []
    for model in _response_models():
        _walk(model, [], "response", False, seen, spots)
    assert not spots, (
        "response times without UtcDatetime or UtcText (stonks.app.serialize): "
        + ", ".join(sorted(set(spots)))
    )


def _is_utc_input(metadata: list[Any]) -> bool:
    """A validator that reads a naive time as UTC. It is judged by what it
    does, since the deployer's contract keeps its own copy of ``as_utc``."""
    naive = datetime(2026, 12, 1, 9, 30)
    return any(
        isinstance(m, AfterValidator) and cast(Any, m.func)(naive) == as_utc(naive)
        for m in metadata
    )


def _naive_inputs(
    tp: Any, metadata: list[Any], where: str, seen: set[type], out: list[str]
) -> None:
    origin = typing.get_origin(tp)
    if origin is typing.Annotated:
        inner, *meta = typing.get_args(tp)
        _naive_inputs(inner, [*metadata, *meta], where, seen, out)
        return
    if tp is datetime:
        if not _is_utc_input(metadata):
            out.append(where)
        return
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        if tp in seen:
            return
        seen.add(tp)
        for name, field in tp.model_fields.items():
            _naive_inputs(field.annotation, list(field.metadata), f"{where}.{name}", seen, out)
        return
    for arg in typing.get_args(tp):
        _naive_inputs(arg, [], where, seen, out)


#: The lab worker posts back the progress tree the server sent it, whose
#: times the server wrote with their offset (UtcDatetime): not a client input.
LAB_WORKER = "/api/lab/worker/"


def _inputs(dependant: Any) -> list[Any]:
    """Query and body parameters of a route and of its dependencies."""
    out = [*dependant.query_params, *dependant.body_params]
    for sub in dependant.dependencies:
        out.extend(_inputs(sub))
    return out


def test_every_request_time_reads_a_naive_value_as_utc():
    """Request bodies and query parameters take times as ``UtcInput``, so a
    time without an offset is read as UTC, never as a naive value."""
    spots: list[str] = []
    seen: set[type] = set()
    for route in _routes():
        if route.path.startswith(LAB_WORKER):
            continue
        for param in _inputs(route.dependant):
            info = param.field_info
            where = f"{sorted(route.methods or ())} {route.path} {param.name}"
            _naive_inputs(info.annotation, list(info.metadata), where, seen, spots)
    assert not spots, "request times without UtcInput: " + ", ".join(sorted(set(spots)))


class _Times(BaseModel):
    at: UtcDatetime
    maybe: UtcDatetime | None = None
    text: UtcText


def test_naive_times_are_written_as_utc_and_aware_ones_kept():
    naive = _Times(at=datetime(2026, 3, 2, 15, 30), text="2026-03-02 15:30:00")
    body = json.loads(naive.model_dump_json())
    assert body["at"] == "2026-03-02T15:30:00Z"
    assert body["text"] == "2026-03-02T15:30:00+00:00"
    assert naive.at.tzinfo is None  # the Python value is unchanged
    aware = _Times(
        at=datetime(2026, 3, 2, 15, 30, tzinfo=UTC),
        maybe=datetime(2026, 3, 2, 15, 30, tzinfo=UTC),
        text="2026-03-02T15:30:00+01:00",
    )
    body = json.loads(aware.model_dump_json())
    assert body["at"] == body["maybe"] == "2026-03-02T15:30:00Z"
    assert body["text"] == "2026-03-02T15:30:00+01:00"


def test_utc_text_keeps_dates_and_other_text():
    assert utc_text(date(2026, 3, 2).isoformat()) == "2026-03-02"
    assert utc_text("not a time at all") == "not a time at all"
    assert utc_text("") == ""
    assert utc_text("2026-03-02T15:30:00Z") == "2026-03-02T15:30:00Z"


def test_the_schema_still_says_date_time():
    props = _Times.model_json_schema(mode="serialization")["properties"]
    assert props["at"]["format"] == "date-time"
    assert props["text"]["type"] == "string"


def test_a_naive_request_time_is_read_as_utc():
    from pydantic import TypeAdapter

    from stonks.app.serialize import UtcInput

    adapter = TypeAdapter(UtcInput)
    assert adapter.validate_python("2026-03-02T15:30:00") == datetime(
        2026, 3, 2, 15, 30, tzinfo=UTC
    )
    aware = adapter.validate_python("2026-03-02T15:30:00+01:00")
    assert aware.utcoffset() is not None and aware.hour == 15
