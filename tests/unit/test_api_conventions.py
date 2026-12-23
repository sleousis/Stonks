"""Shared REST conventions over every route in the checked-in contract
(``web/openapi.json``, kept current by ``test_openapi_contract.py``).

- REQ-API-LIST-4: list filters and sort use one syntax on every route.
- REQ-API-JOBS-2: starting a job answers 202 Accepted with the job.

The rules are written down in ``docs/api/rest.md`` (Conventions).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SPEC_PATH = Path(__file__).resolve().parents[2] / "web" / "openapi.json"
SPEC: dict[str, Any] = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
_METHODS = ("get", "put", "post", "patch", "delete")


def _ops() -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (path, method, op)
        for path, ops in SPEC["paths"].items()
        for method, op in ops.items()
        if method in _METHODS
    ]


def _query(op: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["name"]: p for p in op.get("parameters", []) if p["in"] == "query"}


def _variants(schema: dict[str, Any]) -> list[dict[str, Any]]:
    """The non-null alternatives of a parameter schema."""
    options = schema.get("anyOf") or schema.get("oneOf") or [schema]
    return [s for s in options if s.get("type") != "null"]


# ---- REQ-API-LIST-4: one filter and sort syntax ----------------------------------

#: Names that mean the same as a convention name, so a route never uses them.
SYNONYMS = {
    "from": "since or start",
    "to": "until or end",
    "start_date": "start",
    "end_date": "end",
    "date_from": "since",
    "date_to": "until",
    "after_date": "since",
    "before_date": "until",
    "order": "dir",
    "order_by": "sort",
    "sort_by": "sort",
    "sort_dir": "dir",
    "direction": "dir",
    "page_size": "limit",
    "per_page": "limit",
    "page": "offset",
    "skip": "offset",
}


def test_no_route_uses_a_synonym_of_a_convention_name() -> None:
    bad = sorted(
        f"{method.upper()} {path} {name} (use {SYNONYMS[name]})"
        for path, method, op in _ops()
        for name in _query(op)
        if name in SYNONYMS
    )
    assert not bad, "query names outside the convention: " + ", ".join(bad)


def test_time_windows_are_dates_or_times_and_come_in_pairs() -> None:
    """``since``/``until`` pick records by when they happened, ``start``/
    ``end`` the range of days a series covers. Both are dates or times, and
    ``start`` never comes without ``end``."""
    bad: list[str] = []
    for path, method, op in _ops():
        query = _query(op)
        for name in ("since", "until", "start", "end"):
            if name not in query:
                continue
            formats = {v.get("format") for v in _variants(query[name].get("schema", {}))}
            if not formats or not formats <= {"date", "date-time"}:
                bad.append(f"{method.upper()} {path} {name} is {formats}")
        if ("start" in query) != ("end" in query):
            bad.append(f"{method.upper()} {path} has only one of start and end")
    assert not bad, "; ".join(bad)


def test_sort_names_fields_and_dir_is_asc_or_desc() -> None:
    bad: list[str] = []
    for path, method, op in _ops():
        query = _query(op)
        if "sort" in query:
            schemas = _variants(query["sort"].get("schema", {}))
            if not all(s.get("enum") for s in schemas):
                bad.append(f"{method.upper()} {path} sort is not a closed list of fields")
        if "dir" in query:
            enums = [set(s.get("enum") or ()) for s in _variants(query["dir"].get("schema", {}))]
            if enums != [{"asc", "desc"}]:
                bad.append(f"{method.upper()} {path} dir is {enums}, not asc or desc")
            if "sort" not in query:
                bad.append(f"{method.upper()} {path} has dir without sort")
    assert not bad, "; ".join(bad)


def test_limit_is_a_positive_integer() -> None:
    bad = []
    for path, method, op in _ops():
        limit = _query(op).get("limit")
        if limit is None:
            continue
        schemas = _variants(limit.get("schema", {}))
        if not all(s.get("type") == "integer" and s.get("minimum") == 1 for s in schemas):
            bad.append(f"{method.upper()} {path}")
    assert not bad, "limit must be an integer of at least 1: " + ", ".join(bad)


# ---- REQ-API-JOBS-2: 202 Accepted for a started job ------------------------------

_JOB_REF = "#/components/schemas/Job"

#: Routes that act on a job that already exists: they answer 200.
_ON_A_JOB = ("/cancel", "/complete", "/release")

#: Starts of long work that answer a status view instead of the job.
STARTS_WITHOUT_A_JOB = {("post", "/api/ingest/backfill/start")}


def _success(op: dict[str, Any]) -> dict[str, Any]:
    return {code: body for code, body in op["responses"].items() if code.startswith("2")}


def _returns_job(op: dict[str, Any]) -> bool:
    for body in _success(op).values():
        schema = body.get("content", {}).get("application/json", {}).get("schema", {})
        if schema.get("$ref") == _JOB_REF:
            return True
    return False


def test_every_route_that_starts_a_job_answers_202() -> None:
    bad = sorted(
        f"{method.upper()} {path} answers {sorted(_success(op))}"
        for path, method, op in _ops()
        if method == "post"
        and _returns_job(op)
        and not path.endswith(_ON_A_JOB)
        and list(_success(op)) != ["202"]
    )
    assert not bad, "job starts that do not answer 202: " + ", ".join(bad)


def test_starts_of_long_work_without_a_job_answer_202() -> None:
    for method, path in STARTS_WITHOUT_A_JOB:
        assert list(_success(SPEC["paths"][path][method])) == ["202"], path


def test_a_started_job_says_where_to_follow_it() -> None:
    """The 202 answer of a job start carries ``Location: /api/jobs/{id}``."""
    from stonks.api.routers import _jobs_common
    from stonks.app.jobs import Job

    class _Response:
        headers: dict[str, str] = {}

    job = Job.model_construct(id="j-1")
    response = _Response()
    _jobs_common.accepted(job, response)  # type: ignore[arg-type]
    assert response.headers["Location"] == "/api/jobs/j-1"
