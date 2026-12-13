"""Finds the health checks and runs them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cache

from stonks.core.discovery import discover_instances
from stonks.logging import get_logger
from stonks.people.base import LEVELS, CheckContext, Finding, Person, PersonCheck

_log = get_logger("stonks.people")


@cache
def person_checks() -> dict[str, PersonCheck]:
    """``key -> check`` for every module of :mod:`stonks.people.checks`."""
    return discover_instances("stonks.people.checks", PersonCheck, "key", what="person check")


@dataclass(frozen=True)
class Health:
    #: ``user id -> findings``, what blocks sign-in first.
    findings: dict[str, list[Finding]] = field(default_factory=dict)
    #: Checks that could not run.
    failed: tuple[str, ...] = ()


def run_checks(ctx: CheckContext, people: Sequence[Person]) -> Health:
    """Every check over ``people``. A check that raises is logged and
    counted, and the others still run (REQ-ACCT-PPL-4). A deleted account
    has only that to say."""
    findings: dict[str, list[Finding]] = {}
    failed: list[str] = []
    ids = {p.id for p in people}
    deleted = {p.id for p in people if p.user.deleted}
    if not people:
        return Health()
    for key, check in person_checks().items():
        try:
            found = list(check.find(ctx, people))
        except Exception as exc:
            _log.error("people.check_failed", check=key, error_type=type(exc).__name__)
            failed.append(key)
            continue
        for f in found:
            if f.user_id in ids and (f.user_id not in deleted or key == "account"):
                findings.setdefault(f.user_id, []).append(f)
    for rows in findings.values():
        rows.sort(key=lambda f: LEVELS.index(f.problem.level))
    return Health(findings, tuple(failed))
