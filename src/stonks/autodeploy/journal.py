"""The step journal of the deploy in progress (REQ-OPS-CD-34).

Every step writes a ``start`` line before it runs and an ``end`` or
``fail`` line after, so a crash or a reboot resumes at the right step. A
finished deploy moves the journal aside, so the file only ever holds the
deploy in progress.
"""

from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.autodeploy.contract import JOURNAL_FILE
from stonks.autodeploy.files import append_line, read_lines

Step = Literal[
    "plan",
    "build",
    "rehearse",
    "readiness",
    "drain",
    "backup",
    "swap",
    "gate",
    "release",
    "rollback",
    "failed_down",
    "finished",
]
Event = Literal["start", "end", "fail"]


class JournalEntry(BaseModel):
    deploy_id: str
    step: Step
    event: Event
    at: datetime
    data: dict[str, Any] = Field(default_factory=dict)


@dataclass
class OpenDeploy:
    """A deploy the journal shows started and not finished."""

    deploy_id: str
    entries: list[JournalEntry]
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def last(self) -> JournalEntry:
        return self.entries[-1]

    def reached(self, step: Step) -> bool:
        return any(e.step == step for e in self.entries)

    def ended(self, step: Step) -> bool:
        return any(e.step == step and e.event == "end" for e in self.entries)


class Journal:
    def __init__(self, home: Path) -> None:
        self.path = home / JOURNAL_FILE

    def write(self, deploy_id: str, step: Step, event: Event, at: datetime, **data: Any) -> None:
        append_line(
            self.path, JournalEntry(deploy_id=deploy_id, step=step, event=event, at=at, data=data)
        )

    def open_deploy(self) -> OpenDeploy | None:
        entries = list(read_lines(self.path, JournalEntry))
        if not entries:
            return None
        deploy_id = entries[-1].deploy_id
        mine = [e for e in entries if e.deploy_id == deploy_id]
        if any(e.step == "finished" for e in mine):
            return None
        merged: dict[str, Any] = {}
        for entry in mine:
            merged.update(entry.data)
        return OpenDeploy(deploy_id, mine, merged)

    def finish(self, deploy_id: str, at: datetime, result: str, reason: str | None = None) -> None:
        if reason:
            self.write(deploy_id, "finished", "end", at, result=result, reason=reason)
        else:
            self.write(deploy_id, "finished", "end", at, result=result)
        with contextlib.suppress(OSError):
            os.replace(self.path, self.path.with_name("journal.prev.jsonl"))
