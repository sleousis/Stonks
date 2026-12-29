"""The calendar push seam (REQ-UNIV-CAL-24).

A :class:`CalendarPushProvider` writes events into a calendar a person
picked at an outside provider, after the person gave OAuth consent there.
Stonks keeps only the provider's refresh token (sealed) and never the
person's password. Disconnecting revokes the grant at the provider.

Every event has a stable key (:class:`stonks.calendars.ical.CalendarItem`), so
a push updates an event in place when a report date moves, and removes the
ones that left the person's calendar.

A new provider is one new module in :mod:`stonks.calendars.push` with a
subclass that sets ``name``; the registry finds it.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import ClassVar

from stonks.calendars.ical import CalendarItem


class PushError(RuntimeError):
    """The provider refused or failed; the message is safe to show."""


class CalendarGoneError(PushError):
    """The calendar is not there any more, or the person may not write to it."""


@dataclass(frozen=True)
class PushCalendar:
    id: str
    name: str
    primary: bool = False


#: One all-day event; ``key`` is stable across pushes.
PushEvent = CalendarItem


class CalendarPushProvider(ABC):
    #: Registry key (``google``).
    name: ClassVar[str] = ""
    #: What the console calls it.
    label: ClassVar[str] = ""

    @abstractmethod
    def configured(self) -> bool:
        """True when the operator set the provider up (client id and secret)."""

    @abstractmethod
    def consent_url(self, *, state: str, redirect_uri: str) -> str:
        """Where the browser goes to give consent."""

    @abstractmethod
    def exchange(self, *, code: str, redirect_uri: str) -> str:
        """The refresh token for a consent ``code``."""

    @abstractmethod
    def calendars(self, refresh_token: str) -> list[PushCalendar]:
        """The calendars the person may write to."""

    @abstractmethod
    def push(
        self,
        refresh_token: str,
        calendar_id: str,
        events: Sequence[PushEvent],
        remove: Sequence[str],
        on_done: Callable[[str], None],
    ) -> int:
        """Create or update ``events`` and delete the events keyed ``remove``.
        ``on_done`` hears each key as soon as the provider has it, so a push
        that stops half way is not forgotten. Returns how many events were
        written or deleted. Checks the grant even with nothing to send."""

    @abstractmethod
    def revoke(self, refresh_token: str) -> None:
        """Withdraw the grant at the provider (best effort)."""
