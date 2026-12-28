"""Chat notices for a person who is away (CHAT-PHONE-10, CHAT-PHONE-14).

When a turn ends with an answer, or with a drafted order waiting, while no
tab of the person's is in sight, a person who turned on "Tell me when an
answer is ready" (``notify_on_ready``, off by default) gets one notice
through the notification router: the in-app feed, and Web Push or Telegram
as their switches for the assistant's category say.

A lock screen shows the notice to anyone near the phone, so it reads one
fixed sentence and nothing else: no ticker, amount, figure or answer text.
The link opens the message; the details load in the app after sign-in.

"In sight" is what the console reports: each tab says when it becomes
visible or hidden (``PUT /api/assistant/presence``). With no open chat
stream the person is away whatever was reported (a locked phone drops its
stream). With an open stream and no report at all (an older console), the
person counts as watching, so nobody gets a notice for a chat on screen.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal
from urllib.parse import quote

from stonks.logging import get_logger
from stonks.notify.events import Audience, Event

_log = get_logger("stonks.assistant.ready_notice")

#: The only words a chat notice carries (CHAT-PHONE-14).
ANSWER_READY = "Your assistant answer is ready"
DRAFT_WAITS = "A drafted order waits for review"

NoticeKind = Literal["answer", "draft"]

TEXT: dict[NoticeKind, str] = {"answer": ANSWER_READY, "draft": DRAFT_WAITS}

#: The assistant's own notification category, with its own switches. It
#: also carries the morning briefing (REQ-NOTIF-ROUTE-14).
CATEGORY = "briefing"

#: Tabs remembered per person. A tab that closes says "hidden" first, so
#: older entries only matter for a browser that never said goodbye.
MAX_TABS = 16


def notice_kind(ending: str, drafts: int) -> NoticeKind | None:
    """Which notice a turn's ending earns. A stopped or failed turn sends
    none: there is nothing new to read. A turn that ran out of time has an
    answer (CHAT-FAIL-1), and it is the one a person most likely left."""
    if drafts > 0 or ending == "awaiting_confirm":
        return "draft"
    if ending in ("answered", "awaiting_input", "deadline"):
        return "answer"
    return None


def ready_event(
    owner: str, conversation_id: str, message_id: int, turn_id: str, kind: NoticeKind
) -> Event:
    """The notice: one fixed sentence, no body, a link to the message, and
    one per turn (the dedupe key)."""
    return Event(
        category=CATEGORY,
        title=TEXT[kind],
        body="",
        audience=Audience.users(owner),
        dedupe_key=f"assistant-ready:{turn_id}",
        deep_link=f"/assistant/{quote(conversation_id, safe='')}?m={message_id}",
    )


class ReadyNotices:
    """Presence per tab and the decision to send. ``publish`` is the
    notification router's ``publish`` (a test passes a list's ``append``)."""

    def __init__(self, publish: Callable[[Event], object]) -> None:
        self._publish = publish
        self._tabs: dict[str, dict[str, bool]] = {}

    def report(self, owner: str, client_id: str, *, visible: bool) -> None:
        tabs = self._tabs.setdefault(owner, {})
        tabs.pop(client_id, None)
        tabs[client_id] = visible
        while len(tabs) > MAX_TABS:
            tabs.pop(next(iter(tabs)))

    def tabs(self, owner: str) -> int:
        return len(self._tabs.get(owner, {}))

    def away(self, owner: str, *, open_streams: int) -> bool:
        if open_streams <= 0:
            return True
        tabs = self._tabs.get(owner)
        if not tabs:
            return False
        return not any(tabs.values())

    def after_turn(
        self,
        *,
        owner: str,
        conversation_id: str,
        message_id: int,
        turn_id: str,
        ending: str,
        drafts: int,
        opted_in: bool,
        open_streams: int,
    ) -> Event | None:
        """Send the notice when it is due; the event sent, else None. Never
        raises: a notice that cannot go out never harms the turn."""
        kind = notice_kind(ending, drafts)
        if kind is None or not opted_in or not self.away(owner, open_streams=open_streams):
            return None
        try:
            event = ready_event(owner, conversation_id, message_id, turn_id, kind)
            self._publish(event)
        except Exception as exc:
            _log.warning("assistant.ready_notice_failed", error=type(exc).__name__)
            return None
        return event
