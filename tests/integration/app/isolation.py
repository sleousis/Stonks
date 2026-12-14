"""Shared pieces of the cross-user isolation sweeps (REQ-QUAL-TEST-8,
REQ-ACCT-REG-17): self-registered strangers, a request body built from a
route's schema with another person's ids in it, and a snapshot of every
state row that names that person, so a sweep can prove nothing of theirs
changed."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from stonks.auth import AuthService
from stonks.signup.service import SignupService
from stonks.signup.settings import SignupSettings
from stonks.store.state import SqliteState
from tests.fakes.signup import FakeCaptcha, FakeMailer
from tests.integration.auth.helpers import PASSWORD

#: Both kinds of account the sweeps run with: made by an admin, or made by
#: the person through open sign-up (REQ-ACCT-REG-17).
ACCOUNT_KINDS = ("admin_created", "self_registered")

#: Tables that record the caller's own request. A row there may carry the
#: other person's id because the caller sent it; it is not their data.
REQUEST_LOGS = frozenset(
    {
        "audit_log",
        "api_idempotency",
        "idempotency_keys",
        "request_outcomes",
        "api_requests",
        "login_attempts",
        "rate_limits",
    }
)


# ---- self-registered strangers ---------------------------------------------------


def signup_service(path: Path, auth: AuthService, mailer: FakeMailer) -> SignupService:
    """Open sign-up over ``path``'s state, with a mailer the test can read."""

    @contextmanager
    def factory():
        with SqliteState(path) as state:
            yield state

    return SignupService(
        factory,
        auth=auth,
        settings=SignupSettings,
        mailer=mailer,
        captcha=lambda s: FakeCaptcha(),
        publish=lambda state, event: None,
    )


def self_register(
    signup: SignupService, mailer: FakeMailer, path: Path, email: str, ip: str
) -> str:
    """Sign up and confirm the emailed link, the way a stranger does; the
    new user's id. The account is a trader with ``origin = 'self'``."""
    status = signup.sign_up(
        email=email,
        display_name=email.split("@")[0],
        password=PASSWORD,
        accept_terms=True,
        accept_risk=True,
        ip=ip,
    )
    assert status == "check_email", status
    assert signup.confirm_email(mailer.last("verify").token(), ip=ip) == "verified"
    return self_registered_id(path, email)


def self_registered_id(path: Path, email: str) -> str:
    """The id of the account ``email`` made through open sign-up."""
    with SqliteState(path) as state:
        rows = state.sql("SELECT id, origin FROM users WHERE email = ?", [email])
    assert rows and rows[0]["origin"] == "self", rows
    return str(rows[0]["id"])


# ---- bodies with the other person's ids -------------------------------------------


def fill(schema: Mapping[str, Any], ids: Mapping[str, str], *, name: str = "") -> Any:
    """A value that fits ``schema``, with ``ids[field]`` wherever a field of
    that name appears. Optional fields are left out unless they are ids, so
    the request stays small and reaches the ownership check."""
    defs = schema.get("$defs", {})
    return _fill(schema, ids, name, defs, depth=0)


def _fill(schema: Mapping[str, Any], ids, name: str, defs, depth: int) -> Any:
    if depth > 6:
        return None
    if "$ref" in schema:
        return _fill(defs[schema["$ref"].rsplit("/", 1)[-1]], ids, name, defs, depth + 1)
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            options = [s for s in schema[key] if s.get("type") != "null"] or schema[key]
            return _fill(options[0], ids, name, defs, depth + 1)
    if name in ids:
        return ids[name]
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    if "default" in schema and schema["default"] is not None:
        return schema["default"]
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        props = schema.get("properties", {})
        required = set(schema.get("required", ()))
        return {
            key: _fill(sub, ids, key, defs, depth + 1)
            for key, sub in props.items()
            if key in required or key in ids or key.rstrip("s") + "_id" in ids
        }
    if kind == "array":
        item = _fill(schema.get("items", {}), ids, name.rstrip("s") + "_id", defs, depth + 1)
        return [item] * max(1, int(schema.get("minItems", 1)))
    if kind == "integer":
        return max(1, int(schema.get("minimum", 1)))
    if kind == "number":
        return float(max(1, schema.get("minimum", 1)))
    if kind == "boolean":
        return True
    if kind == "string":
        fmt = schema.get("format")
        if fmt == "date":
            return "2026-03-02"
        if fmt == "date-time":
            return "2026-03-02T12:00:00+00:00"
        return "x" * max(1, int(schema.get("minLength", 1)))
    return None


def body_schema(route: Any) -> dict[str, Any] | None:
    """The JSON schema of a FastAPI route's body, or None without one."""
    field = getattr(route, "body_field", None)
    if field is None:
        return None
    return TypeAdapter(field.field_info.annotation).json_schema()


# ---- the other person's rows -------------------------------------------------------


def rows_naming(path: Path, keys: Iterable[str]) -> dict[str, set[str]]:
    """Every state row, per table, whose values mention one of ``keys``."""
    keys = [k for k in keys if k]
    out: dict[str, set[str]] = {}
    with SqliteState(path) as state:
        tables = [
            r["name"]
            for r in state.sql(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        for table in tables:
            hits = set()
            for row in state.sql(f'SELECT * FROM "{table}"'):
                text = json.dumps(dict(row), default=str, sort_keys=True)
                if any(k in text for k in keys):
                    hits.add(text)
            if hits:
                out[table] = hits
    return out


def changes(before: dict[str, set[str]], after: dict[str, set[str]]) -> list[str]:
    """What changed among the rows that name the other person: a row
    changed or gone, or a new row outside the request logs."""
    problems = []
    for table in sorted(set(before) | set(after)):
        old, new = before.get(table, set()), after.get(table, set())
        problems += [f"{table}: changed or removed {row}" for row in sorted(old - new)]
        if table not in REQUEST_LOGS:
            problems += [f"{table}: new row {row}" for row in sorted(new - old)]
    return problems
