"""Tasks of a person's own: a saved question that runs on a schedule
(CHAT-TASK, docs/assistant.md).

This module holds the rules and no storage: when a task runs next, the
words a run sends the model, and whether its end tells the person.

A run is silent in two cases, and code decides the second one:

- The person gave a condition ("only when it fell 3%") and the model's last
  line says it is not met. A missing line tells, so nothing is held back by
  mistake.
- Every tool of the run returned the same data as the last time the person
  was told (:func:`evidence`). The words of an answer change from run to
  run, so they are never compared.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator
from pydantic.alias_generators import to_camel

from stonks.scheduling.calendar import EXCHANGE_CALENDARS, NO_OPENING
from stonks.scheduling.triggers import DailyTrigger, SessionTrigger, Trigger

#: Exchanges a task can follow: every one with an open and a close, and Athens.
CALENDARS: frozenset[str] = (frozenset(EXCHANGE_CALENDARS.values()) - NO_OPENING - {"CMES"}) | {
    "ASEX"
}
#: A session task runs at most this long before or after the open or close.
MAX_OFFSET_MINUTES = 12 * 60


class TaskSettings(BaseModel):
    """``[assistant.tasks]``: the repeated tasks people set up themselves."""

    model_config = ConfigDict(extra="forbid")

    #: People may have tasks. Off: none runs, and the page says so.
    enabled: bool = True
    #: Tasks per person. All share one graphics card.
    max_per_person: int = Field(default=10, ge=1, le=100)
    #: A run that could not start this long after its time is missed. It is
    #: never caught up later.
    late_minutes: float = Field(default=60.0, gt=0, le=1440)
    #: The longest one run may take, its wait for the model included.
    run_minutes: float = Field(default=10.0, gt=0, le=120)
    #: Runs kept per task for its history.
    keep_runs: int = Field(default=30, ge=1, le=1000)
    #: Answer with the model that is loaded when it is one of the
    #: assistant's, so a task starts no model switch (CHAT-MODEL-28).
    use_loaded_model: bool = True


# ---- when it runs ------------------------------------------------------------------


class _Schedule(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, alias_generator=to_camel, populate_by_name=True
    )


class DailySchedule(_Schedule):
    """At a time of the person's own day, every day or on chosen days."""

    type: Literal["daily"] = "daily"
    at: time
    timezone: str = Field(max_length=64)
    #: 0 = Monday ... 6 = Sunday. Null: every day.
    weekdays: list[Annotated[int, Field(ge=0, le=6)]] | None = Field(default=None, min_length=1)

    @field_validator("at")
    @classmethod
    def _whole_minute(cls, value: time) -> time:
        return time(value.hour, value.minute)

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (KeyError, ValueError, OSError) as exc:
            raise ValueError("unknown time zone") from exc
        return value

    @field_validator("weekdays")
    @classmethod
    def _each_once(cls, value: list[int] | None) -> list[int] | None:
        return None if value is None else sorted(set(value))

    def trigger(self) -> Trigger:
        days = frozenset(self.weekdays) if self.weekdays is not None else None
        return DailyTrigger(at=self.at, tz=self.timezone, weekdays=days)


class SessionSchedule(_Schedule):
    """Around the open or the close of an exchange, on its trading days."""

    type: Literal["session"] = "session"
    calendar: str = Field(max_length=16)
    anchor: Literal["open", "close"] = "close"
    #: Minutes after the open or close. Below zero: before it.
    offset_minutes: int = Field(default=0, ge=-MAX_OFFSET_MINUTES, le=MAX_OFFSET_MINUTES)

    @field_validator("calendar")
    @classmethod
    def _known_calendar(cls, value: str) -> str:
        if value not in CALENDARS:
            raise ValueError("unknown exchange")
        return value

    def trigger(self) -> Trigger:
        return SessionTrigger(self.calendar, self.anchor, timedelta(minutes=self.offset_minutes))


Schedule = Annotated[DailySchedule | SessionSchedule, Field(discriminator="type")]
_SCHEDULE: TypeAdapter[DailySchedule | SessionSchedule] = TypeAdapter(Schedule)


def read_schedule(text: str) -> DailySchedule | SessionSchedule:
    return _SCHEDULE.validate_json(text)


def next_run(schedule: DailySchedule | SessionSchedule, after: datetime) -> datetime | None:
    """The first time after ``after`` (UTC), or None when the calendar has none."""
    fire = schedule.trigger().next_fire(after)
    return fire.scheduled_for if fire is not None else None


# ---- what a run sends --------------------------------------------------------------

#: For every turn with nobody there, a briefing's too.
UNATTENDED_NOTE = (
    "This runs on a schedule and nobody is here. Never ask a question: take the most"
    " sensible reading and say in one line what you assumed. You can only read. Never offer"
    " to do something next, and never suggest a trade. Read everything again with your tools."
)
#: Added when the task has a condition.
VERDICT_NOTE = (
    "The person wants to hear from you only when their condition is met. Check it with your"
    " tools. After your answer write one last line in English, exactly TELL: yes when it is"
    " met or could not be checked, or exactly TELL: no when it is not met."
)

_VERDICT = re.compile(r"^[\s*_`>#-]*TELL:[\s*_`]*(yes|no)[\s*_`.!]*$", re.IGNORECASE | re.MULTILINE)


def prompt(question: str, condition: str | None) -> str:
    """The person's own words, as their message in the chat."""
    if not condition:
        return question
    from stonks.assistant import last_answer  # the settings import this module

    lead = "Πες μου μόνο όταν ισχύει:" if last_answer.is_greek(question) else "Tell me only when:"
    return f"{question}\n\n{lead} {condition}"


def notes(condition: str | None) -> tuple[str, ...]:
    return (UNATTENDED_NOTE, VERDICT_NOTE) if condition else (UNATTENDED_NOTE,)


def verdict(text: str) -> tuple[bool, str]:
    """``(tell, the answer without its verdict lines)``. The last one counts."""
    found = _VERDICT.findall(text)
    if not found:
        return True, text
    rest = re.sub(r"\n{3,}", "\n\n", _VERDICT.sub("", text)).strip()
    return found[-1].lower() == "yes", rest


# ---- did anything change -----------------------------------------------------------

_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?")
#: How old a figure was when it was read, which every read changes.
_AGE = re.compile(r'"\w*(?:age|elapsed|duration)_(?:s|ms|seconds)"\s*:\s*[\d.]+')
#: A time this close to the run is the time of the read, not a fact it read.
_READ_NOW = timedelta(minutes=30)
#: The start of the answer to a call the server refused: no data in it.
_REFUSED = "Not run:"


def _without_clock(text: str, ran_at: datetime) -> str:
    """``text`` with the time of the read taken out: today's date and every
    time close to the run."""

    def stamp(match: re.Match[str]) -> str:
        try:
            at = datetime.fromisoformat(match.group(0))
        except ValueError:
            return match.group(0)
        at = at if at.tzinfo is not None else at.replace(tzinfo=UTC)
        return "now" if abs(at - ran_at) <= _READ_NOW else match.group(0)

    return _STAMP.sub(stamp, _AGE.sub("", text)).replace(ran_at.date().isoformat(), "today")


def evidence(results: Iterable[tuple[str, str]], ran_at: datetime) -> str | None:
    """A digest of what a run read, from its ``(tool, stored result)`` rows.
    None when it read nothing or a read failed: that is never "the same"."""
    from stonks.assistant.catalog import META_TOOLS  # the settings import this module

    rows: set[str] = set()
    for tool, text in results:
        if tool in META_TOOLS:  # no data of the person's or the market's in them
            continue
        try:
            payload = json.loads(text)
        except ValueError:  # a shortened result: compared as it is
            payload = None
        if isinstance(payload, dict) and payload.get("ok") is False:
            if str(payload.get("error") or "").startswith(_REFUSED):
                continue
            return None
        rows.add(f"{tool}\n{_without_clock(text, ran_at)}")
    if not rows:
        return None
    return hashlib.sha256("\x00".join(sorted(rows)).encode()).hexdigest()
