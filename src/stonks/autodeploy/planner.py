"""Which commit to deploy and when: the quiet period, superseded heads,
the checks verdict, the newest green fallback and the runtime-change
filter (REQ-OPS-CD-2, CD-4, CD-5, CD-6). Pure functions over plain data."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from stonks.autodeploy.github import CheckRun


@dataclass(frozen=True)
class ChecksVerdict:
    state: Literal["green", "pending", "failed"]
    #: check name -> success, failure, pending or missing
    checks: dict[str, str]
    failed_check: str | None = None
    reason: str | None = None


def judge_checks(
    runs: Mapping[str, CheckRun],
    required: Iterable[str],
    *,
    waited: timedelta,
    timeout: timedelta,
) -> ChecksVerdict:
    """Green only when every required check has a ``success`` run on this
    sha. A failure, a cancel or no result within ``timeout`` fails it."""
    states = {name: runs[name].state if name in runs else "missing" for name in required}
    for name, state in states.items():
        if state == "failure":
            conclusion = runs[name].conclusion or "failure"
            word = {"cancelled": "was cancelled", "timed_out": "timed out"}.get(
                conclusion, "failed"
            )
            return ChecksVerdict("failed", states, name, f"check {name} {word} on main")
    if all(state == "success" for state in states.values()):
        return ChecksVerdict("green", states)
    if waited >= timeout:
        name = next(n for n, s in states.items() if s != "success")
        what = "never reported" if states[name] == "missing" else "did not finish"
        minutes = int(timeout.total_seconds() // 60)
        return ChecksVerdict(
            "failed", states, name, f"check {name} {what} within {minutes} minutes"
        )
    return ChecksVerdict("pending", states)


#: Paths that never change the running app (CD-6). Markdown inside ``src/``
#: and ``tests/`` is read by code and tests, so it counts as code.
def is_runtime_path(path: str) -> bool:
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    if path.startswith(("src/", "tests/")):
        return True
    if path.startswith((".github/", "docs/")):
        return False
    return not path.lower().endswith(".md")


def is_runtime_change(paths: Iterable[str]) -> bool:
    """``True`` when any changed path can change the running app. An empty
    diff (a revert of a revert) is no runtime change."""
    return any(is_runtime_path(p) for p in paths)


class WatchState(BaseModel):
    """What the watcher remembers between polls (``watch.json``)."""

    head: str | None = None
    head_seen_at: datetime | None = None
    #: Heads seen and not deployed yet, oldest first.
    pending: list[str] = Field(default_factory=list)
    #: Heads already recorded as skipped (their checks failed).
    skipped: list[str] = Field(default_factory=list)
    #: The commit a Deploy now asked for, which skips the quiet period.
    deploy_now: bool = False


def observe_head(state: WatchState, head: str, now: datetime, running: str | None) -> list[str]:
    """Record a poll of ``main``. Returns the heads a newer head superseded
    (each is recorded once). A head equal to the running release clears the
    queue."""
    if head == state.head:
        return []
    superseded: list[str] = []
    if head == running:
        state.pending = []
    else:
        superseded = [sha for sha in state.pending if sha != head]
        state.pending = [head]
    state.head = head
    state.head_seen_at = now
    return superseded


def quiet_over(state: WatchState, now: datetime, quiet_seconds: int) -> bool:
    """The burst is over: no newer head for ``quiet_seconds`` (CD-4), or an
    admin asked for Deploy now (CD-11)."""
    if state.deploy_now:
        return True
    if state.head_seen_at is None:
        return False
    return now - state.head_seen_at >= timedelta(seconds=quiet_seconds)


def newest_green(candidates: Iterable[tuple[str, ChecksVerdict]]) -> str | None:
    """The first green sha of ``candidates`` (newest first), CD-5."""
    for sha, verdict in candidates:
        if verdict.state == "green":
            return sha
    return None
