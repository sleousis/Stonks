"""What a calendar push wrote and where (``calendar_push_links.pushed_json``).

``events`` maps each event key in the chosen calendar to a hash of what was
sent, so a push sends only what is new or changed. An empty hash means "may
be there, send it again". ``leave`` names the calendars chosen before and
the event keys still to delete there.

Rows from before this shape hold a plain list of keys, read as events to
send again.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field

from stonks.calendars.push.base import PushEvent


def event_hash(event: PushEvent) -> str:
    text = json.dumps([event.day.isoformat(), event.summary, event.description])
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass
class PushedState:
    events: dict[str, str] = field(default_factory=dict)
    leave: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def parse(cls, text: str | None) -> PushedState:
        raw = json.loads(text or "[]")
        if isinstance(raw, list):
            return cls(events=dict.fromkeys(map(str, raw), ""))
        return cls(events=dict(raw.get("events", {})), leave=dict(raw.get("leave", {})))

    def dump(self) -> str:
        return json.dumps({"events": self.events, "leave": self.leave}, sort_keys=True)

    def move(self, old: str | None, new: str | None) -> None:
        """The person picked calendar ``new`` instead of ``old`` (``None``:
        no calendar for now). What ``old`` holds is deleted by a later push."""
        if old == new:
            return
        if old is not None and self.events:
            self.leave[old] = sorted({*self.leave.get(old, ()), *self.events})
        self.events = dict.fromkeys(self.leave.pop(new, ()) if new is not None else (), "")

    def left(self, calendar_id: str, keys: Iterable[str]) -> None:
        """``keys`` are gone from a calendar chosen before."""
        rest = sorted(set(self.leave.get(calendar_id, ())) - set(keys))
        if rest:
            self.leave[calendar_id] = rest
        else:
            self.leave.pop(calendar_id, None)
