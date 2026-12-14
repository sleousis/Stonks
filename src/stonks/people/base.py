"""The seam of the people portal's health checks."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import ClassVar, Literal

from stonks.accounts import User
from stonks.auth.settings import AuthSettings
from stonks.notify.channels import Channel
from stonks.people.settings import PeopleSettings
from stonks.store.state import SqliteState

#: ``blocked``: the person cannot sign in. ``warning``: something they use
#: does not work. ``note``: worth knowing, nothing to fix.
Level = Literal["blocked", "warning", "note"]
#: The fix an admin can start from the page.
Action = Literal["enable", "approve", "resend_confirmation", "resend_invite", "unlock", "send_test"]
LEVELS: tuple[Level, ...] = ("blocked", "warning", "note")


@dataclass(frozen=True)
class Problem:
    """One thing a check can find. ``text`` says what is wrong and ``fix``
    what to do, each one or more full sentences with ``{named}`` values. The
    sentences are the keys of the console's Greek catalogue."""

    code: str
    level: Level
    text: str
    fix: str
    action: Action | None = None


@dataclass(frozen=True)
class Finding:
    """A problem one person has, with the values its sentences name."""

    user_id: str
    problem: Problem
    values: Mapping[str, str | int] = field(default_factory=dict)


@dataclass(frozen=True)
class Person:
    """Who a check looks at: identity and sign-in status, never holdings."""

    user: User
    mfa_enrolled: bool
    #: Added with an invite link and no password chosen yet.
    invited: bool = False

    @property
    def id(self) -> str:
        return self.user.id


@dataclass(frozen=True)
class CheckContext:
    state: SqliteState
    now: datetime
    settings: PeopleSettings
    auth: AuthSettings
    #: Current versions of the legal documents (empty: none is asked).
    consent_versions: Mapping[str, int]
    #: The notification channels this server can send on.
    channels: Mapping[str, Channel]
    #: This server can send account emails.
    email_works: bool

    @property
    def since(self) -> str:
        """The start of the window, as the state tables write times."""
        start = self.now - timedelta(days=self.settings.window_days)
        return start.isoformat(timespec="seconds")


class PersonCheck(ABC):
    """One reason something may not work for a person. ``find`` takes many
    people at once, so the list and one person's page share every check."""

    key: ClassVar[str]
    #: Every problem the check can report (the catalogue test reads them).
    problems: ClassVar[tuple[Problem, ...]]

    @abstractmethod
    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]: ...


def marks(people: Sequence[Person]) -> str:
    """``?, ?, ?`` for an ``IN`` over the people's ids."""
    return ", ".join("?" for _ in people)
