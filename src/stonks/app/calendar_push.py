"""CalendarPushService: write a person's earnings and ex-dividend dates into
a calendar they pick at Google (REQ-UNIV-CAL-24).

The subscribe-by-URL feed (:mod:`stonks.app.calendar_feeds`) is refreshed on
Google's schedule, often hours late, and Google must reach the URL. The
push is the other way round: Stonks calls the Google Calendar API after
each calendar refresh, so a change shows within minutes, and it works on a
private install that Google cannot reach.

Flow: :meth:`start` returns Google's consent URL with a one-time state;
Google sends the browser back to :meth:`finish`, which keeps the refresh
token sealed with ``STONKS_SECRET_KEYS``; the person picks a calendar
(:meth:`choose`); a background job per person writes the events
(:meth:`submit_push`, and :meth:`submit_all` for everyone linked after each
``calendars_refresh``). :meth:`disconnect`
revokes the grant at Google and deletes the link.

A push sends only what is new or changed and records each event as Google
takes it (:mod:`stonks.app.calendar_push_state`), so one that stops half way
goes on where it stopped. After a change of calendar the next push deletes
the events from the calendar used before.

The provider sits behind :class:`~stonks.calendars.push.base.CalendarPushProvider`.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel

from stonks.app.calendar_feeds import CalendarFeedService
from stonks.app.calendar_push_state import PushedState, event_hash
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.serialize import UtcDatetime
from stonks.app.upstream import call_upstream
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.calendars.ical import calendar_items
from stonks.calendars.push.base import CalendarGoneError, CalendarPushProvider, PushError, PushEvent
from stonks.calendars.push.registry import provider_classes
from stonks.calendars.push.settings import CalendarPushSettings
from stonks.calendars.tracking import tracked_tickers
from stonks.core.cancel import checkpoint
from stonks.logging import get_logger
from stonks.security import SecretBox

_log = get_logger("stonks.calendar_push")

CALENDAR_PUSH_JOB = "calendar_push"
#: The job lane pushes run on, one at a time.
CALENDAR_PUSH_LANE = "calendar_push"
#: The path Google sends the browser back to, after the provider name.
CALLBACK_PATH = "/api/calendars/push/{provider}/callback"
#: Where the console shows the result of a consent.
CONSOLE_PATH = "/calendar"

ProviderFactory = Callable[[str, CalendarPushSettings], CalendarPushProvider]


class CalendarPushStatus(BaseModel):
    provider: str
    label: str
    #: The operator set the provider up (client id and secret, a public base
    #: URL and the encryption keys); otherwise the console explains it.
    available: bool
    #: Why it is not available, in words.
    unavailable_reason: str | None = None
    connected: bool = False
    calendar_id: str | None = None
    calendar_name: str | None = None
    connected_at: UtcDatetime | None = None
    last_push_at: UtcDatetime | None = None
    last_error: str | None = None


class ConsentStarted(BaseModel):
    #: Open this in the browser to give consent at the provider.
    url: str


class PushCalendarView(BaseModel):
    id: str
    name: str
    primary: bool = False


class ChoosePushCalendar(BaseModel):
    calendar_id: str
    calendar_name: str | None = None


class CalendarPushResult(BaseModel):
    people: int
    events: int
    failed: int


def _default_factory(name: str, settings: CalendarPushSettings) -> CalendarPushProvider:
    cls = provider_classes().get(name)
    if cls is None:
        raise NotFoundError(f"no calendar provider {name!r}")
    return cls(settings)  # type: ignore[call-arg]  # providers take their settings


def _utcnow() -> datetime:
    return datetime.now(UTC)


def push_link_aad(user_id: str, provider: str) -> str:
    return f"calendar_push:{provider}:{user_id}"


class CalendarPushService:
    def __init__(
        self,
        context: AppContext,
        feeds: CalendarFeedService,
        runner: JobRunner | None = None,
        *,
        factory: ProviderFactory | None = None,
        box: Callable[[], SecretBox | None] | None = None,
        base_url: Callable[[], str | None] | None = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._ctx = context
        self._feeds = feeds
        self._factory = factory or _default_factory
        self._box = box or _env_box
        self._base_url = base_url or CalendarFeedService._public_base_url
        self._clock = clock
        self._runner = runner
        #: One provider, so one HTTP client, per name and settings.
        self._providers: dict[tuple[str, str], CalendarPushProvider] = {}
        if runner is not None:
            # One person's push is short: a restart waits for it (P49). Pushes
            # share one lane, so a slow Google never takes the workers that
            # backtests and lab runs need. A person can cancel their own.
            runner.register(
                CALENDAR_PUSH_JOB,
                self._handle_push,
                lock=CALENDAR_PUSH_LANE,
                operation=False,
                restart="wait",
                cancellable=True,
            )

    # ---- helpers ------------------------------------------------------------

    def _upstream[T](self, provider: CalendarPushProvider, fn: Callable[[], T]) -> T:
        """``fn`` with the request deadline for vendor calls (REQ-API-ERR-12):
        503 ``upstream_unavailable`` naming the provider after 10 s."""
        return call_upstream(
            provider.label or provider.name,
            fn,
            timeout=self._ctx.settings.api.upstream_timeout_seconds,
        )

    def _provider(self, name: str) -> CalendarPushProvider:
        settings = self._ctx.settings.calendar_push
        key = (name, settings.model_dump_json())
        provider = self._providers.get(key)
        if provider is None:
            provider = self._providers.setdefault(key, self._factory(name, settings))
        return provider

    def _redirect_uri(self, name: str) -> str | None:
        base = self._base_url()
        return f"{base.rstrip('/')}{CALLBACK_PATH.format(provider=name)}" if base else None

    def _why_unavailable(self, provider: CalendarPushProvider) -> str | None:
        if not provider.configured():
            return (
                f"{provider.label} is not set up on this server. An admin adds a Google OAuth "
                "client (docs/calendars.md)."
            )
        if self._redirect_uri(provider.name) is None:
            return "An admin must set the server's public address (public_base_url) first."
        if self._box() is None:
            return "An admin must set STONKS_SECRET_KEYS first, to keep the access sealed."
        return None

    def _link(self, user_id: str) -> Any:
        with self._ctx.state() as state:
            rows = state.sql("SELECT * FROM calendar_push_links WHERE user_id = ?", [user_id])
        return rows[0] if rows else None

    def _refresh_token(self, link: Any) -> str:
        box = self._box()
        if box is None:
            raise PushError("the encryption keys are not set on this server")
        return box.open(
            link["refresh_token_enc"], aad=push_link_aad(link["user_id"], link["provider"])
        ).decode()

    # ---- reads --------------------------------------------------------------

    def status(self, principal: Principal) -> list[CalendarPushStatus]:
        require(principal, Permission.READ)
        link = self._link(principal.user_id)
        out = []
        for name in provider_classes():
            provider = self._provider(name)
            reason = self._why_unavailable(provider)
            view = CalendarPushStatus(
                provider=name,
                label=provider.label,
                available=reason is None,
                unavailable_reason=reason,
            )
            if link is not None and link["provider"] == name:
                view.connected = True
                view.calendar_id = link["calendar_id"]
                view.calendar_name = link["calendar_name"]
                view.connected_at = datetime.fromisoformat(link["connected_at"])
                if link["last_push_at"]:
                    view.last_push_at = datetime.fromisoformat(link["last_push_at"])
                view.last_error = link["last_error"]
            out.append(view)
        return out

    # ---- consent ------------------------------------------------------------

    def start(self, principal: Principal, name: str) -> ConsentStarted:
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        provider = self._provider(name)
        reason = self._why_unavailable(provider)
        if reason is not None:
            raise ConflictError(reason)
        state_value = secrets.token_urlsafe(24)
        now = self._clock()
        cutoff = now - timedelta(minutes=self._ctx.settings.calendar_push.consent_minutes)
        with self._ctx.state() as state, state.transaction():
            state.execute(
                "DELETE FROM calendar_push_states WHERE created_at < ? OR user_id = ?",
                [cutoff.isoformat(), principal.user_id],
            )
            state.execute(
                "INSERT INTO calendar_push_states (state, user_id, provider, created_at)"
                " VALUES (?, ?, ?, ?)",
                [state_value, principal.user_id, name, now.isoformat()],
            )
        redirect = self._redirect_uri(name)
        assert redirect is not None  # checked by _why_unavailable
        return ConsentStarted(url=provider.consent_url(state=state_value, redirect_uri=redirect))

    def finish(self, principal: Principal, name: str, *, code: str, state_value: str) -> None:
        """Keep the grant from a consent this person started."""
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        now = self._clock()
        cutoff = now - timedelta(minutes=self._ctx.settings.calendar_push.consent_minutes)
        with self._ctx.state() as state, state.transaction():
            rows = state.sql(
                "SELECT user_id, provider, created_at FROM calendar_push_states WHERE state = ?",
                [state_value],
            )
            state.execute("DELETE FROM calendar_push_states WHERE state = ?", [state_value])
        if (
            not rows
            or rows[0]["user_id"] != principal.user_id
            or rows[0]["provider"] != name
            or datetime.fromisoformat(rows[0]["created_at"]) < cutoff
        ):
            raise ValidationError("this consent expired or was not started here; start it again")
        provider = self._provider(name)
        redirect = self._redirect_uri(name)
        box = self._box()
        if redirect is None or box is None:
            raise ConflictError(self._why_unavailable(provider) or "not available")
        try:
            token = self._upstream(
                provider, lambda: provider.exchange(code=code, redirect_uri=redirect)
            )
        except PushError as exc:
            raise ConflictError(str(exc)) from None
        sealed = box.seal(token.encode(), aad=push_link_aad(principal.user_id, name)).token
        with self._ctx.state() as state, state.transaction():
            rows = state.sql(
                "SELECT * FROM calendar_push_links WHERE user_id = ?", [principal.user_id]
            )
            old = rows[0] if rows else None
            pushed = PushedState()
            if old is not None and old["provider"] == name:
                pushed = PushedState.parse(old["pushed_json"])
                pushed.move(old["calendar_id"], None)
            state.execute("DELETE FROM calendar_push_links WHERE user_id = ?", [principal.user_id])
            state.execute(
                "INSERT INTO calendar_push_links (user_id, provider, refresh_token_enc,"
                " connected_at, pushed_json) VALUES (?, ?, ?, ?, ?)",
                [principal.user_id, name, sealed, now.isoformat(), pushed.dump()],
            )
        # At one provider the old and the new grant are one authorization:
        # revoking the old token would end the new one too.
        if old is not None and old["provider"] != name:
            self._revoke_quietly(old)

    # ---- calendar choice ------------------------------------------------------

    def calendars(self, principal: Principal) -> list[PushCalendarView]:
        require(principal, Permission.READ)
        link = self._link(principal.user_id)
        if link is None:
            raise NotFoundError("connect a calendar first")
        provider = self._provider(link["provider"])
        refresh = self._refresh_token(link)
        try:
            found = self._upstream(provider, lambda: provider.calendars(refresh))
        except PushError as exc:
            raise ConflictError(str(exc)) from None
        return [PushCalendarView(id=c.id, name=c.name, primary=c.primary) for c in found]

    def choose(self, principal: Principal, body: ChoosePushCalendar) -> CalendarPushStatus:
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        link = self._link(principal.user_id)
        if link is None:
            raise NotFoundError("connect a calendar first")
        known = {c.id: c for c in self.calendars(principal)}
        if body.calendar_id not in known:
            raise ValidationError("pick one of the calendars you can write to")
        with self._ctx.state() as state, state.transaction():
            rows = state.sql(
                "SELECT calendar_id, pushed_json FROM calendar_push_links WHERE user_id = ?",
                [principal.user_id],
            )
            if not rows:
                raise NotFoundError("connect a calendar first")
            pushed = PushedState.parse(rows[0]["pushed_json"])
            pushed.move(rows[0]["calendar_id"], body.calendar_id)
            state.execute(
                "UPDATE calendar_push_links SET calendar_id = ?, calendar_name = ?,"
                " pushed_json = ? WHERE user_id = ?",
                [
                    body.calendar_id,
                    known[body.calendar_id].name,
                    pushed.dump(),
                    principal.user_id,
                ],
            )
        return next(s for s in self.status(principal) if s.provider == link["provider"])

    def disconnect(self, principal: Principal) -> None:
        """Revoke the grant at the provider and forget it. Always allowed."""
        require(principal, Permission.READ)
        link = self._link(principal.user_id)
        if link is None:
            return
        with self._ctx.state() as state:
            state.execute("DELETE FROM calendar_push_links WHERE user_id = ?", [principal.user_id])
        self._revoke_quietly(link)

    def _revoke_quietly(self, link: Any) -> None:
        try:
            self._provider(link["provider"]).revoke(self._refresh_token(link))
        except Exception as exc:
            _log.warning("calendar_push.revoke_failed", error=type(exc).__name__)

    # ---- pushing ------------------------------------------------------------

    def submit_push(self, principal: Principal) -> Job:
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        link = self._link(principal.user_id)
        if link is None or not link["calendar_id"]:
            raise ConflictError("connect a calendar and pick one first")
        return self._submit(principal.user_id)

    def submit_all(self) -> list[Job]:
        """Queue a push for every linked person, each a job of their own, and
        return at once. A person whose push still waits to start is left
        out: it reads the calendars when it starts. A push that cannot be
        queued is noted on the person's link."""
        if self._runner is None:  # pragma: no cover - wiring error
            raise RuntimeError("CalendarPushService has no job runner")
        waiting = {
            job.params.get("user_id")
            for job in self._runner.store.pending([CALENDAR_PUSH_JOB])
            if job.status == "queued"
        }
        jobs: list[Job] = []
        for link in self._links():
            user_id = link["user_id"]
            if user_id in waiting:
                continue
            try:
                jobs.append(self._submit(user_id))
            except Exception as exc:
                _log.warning("calendar_push.not_queued", user_id=user_id, error=type(exc).__name__)
                self._note_error(user_id, "the push could not start")
        return jobs

    def _submit(self, user_id: str) -> Job:
        if self._runner is None:  # pragma: no cover - wiring error
            raise RuntimeError("CalendarPushService has no job runner")
        return self._runner.submit(CALENDAR_PUSH_JOB, {"user_id": user_id}, owner_id=user_id)

    def _links(self) -> list[Any]:
        """The links of active people who picked a calendar."""
        with self._ctx.state() as state:
            return state.sql(
                "SELECT l.* FROM calendar_push_links l JOIN users u ON u.id = l.user_id"
                " WHERE l.calendar_id IS NOT NULL AND u.status = 'active'"
                " AND u.deleted_at IS NULL ORDER BY l.user_id"
            )

    def _note_error(self, user_id: str, error: str) -> None:
        with self._ctx.state() as state:
            state.execute(
                "UPDATE calendar_push_links SET last_error = ? WHERE user_id = ?", [error, user_id]
            )

    def _handle_push(self, params: dict[str, Any], ctx: JobContext) -> CalendarPushResult:
        return self.push([str(params["user_id"])])

    def push(self, user_ids: list[str]) -> CalendarPushResult:
        """Push the calendars of ``user_ids``. One person's failure is
        recorded on their link and never stops the rest."""
        links = [r for r in self._links() if r["user_id"] in user_ids]
        events = failed = 0
        for link in links:
            checkpoint()
            try:
                events += self._push_one(link)
                error = None
            except Exception as exc:
                failed += 1
                error = str(exc) if isinstance(exc, PushError) else "the push failed"
                _log.warning("calendar_push.failed", user_id=link["user_id"], error=error)
            with self._ctx.state() as state:
                state.execute(
                    "UPDATE calendar_push_links SET last_error = ?, last_push_at = ?"
                    " WHERE user_id = ?",
                    [error, self._clock().isoformat(), link["user_id"]],
                )
        return CalendarPushResult(people=len(links), events=events, failed=failed)

    def _push_one(self, link: Any) -> int:
        with self._ctx.state() as state:
            tickers = tracked_tickers(state, link["user_id"])
        earnings, dividends = self._feeds.events(tickers, self._clock())
        events = calendar_items(earnings, dividends)
        hashes = {e.key: event_hash(e) for e in events}
        pushed = PushedState.parse(link["pushed_json"])
        send = [e for e in events if pushed.events.get(e.key) != hashes[e.key]]
        remove = sorted(set(pushed.events) - set(hashes))

        # Named before they are sent: whatever stops this push, the next one
        # knows every event that may be in the calendar.
        def expect(now: PushedState) -> None:
            now.events.update({e.key: "" for e in send})

        if not self._update_pushed(link, expect):
            return 0  # another calendar was picked meanwhile
        self._push_to(link, link["calendar_id"], send, remove, hashes)
        for calendar_id, keys in pushed.leave.items():
            if not self._update_pushed(link, lambda now: None):
                break  # it may be the calendar picked just now
            try:
                self._push_to(link, calendar_id, [], keys, {})
            except CalendarGoneError as exc:
                # deleted at Google, or of an account that is not linked any more
                _log.warning("calendar_push.old_calendar_gone", error=str(exc))
                self._update_pushed(link, lambda now, c=calendar_id, k=keys: now.left(c, k))
        return len(events)

    def _push_to(
        self,
        link: Any,
        calendar_id: str,
        send: list[PushEvent],
        remove: list[str],
        hashes: dict[str, str],
    ) -> None:
        """One push to one calendar, recorded also when it stops half way."""
        done: list[str] = []

        def took(key: str) -> None:
            done.append(key)
            checkpoint()  # a cancelled push stops between two events

        def record(now: PushedState) -> None:
            if calendar_id != link["calendar_id"]:
                now.left(calendar_id, done)
                return
            for key in done:
                if key in hashes:
                    now.events[key] = hashes[key]
                else:
                    now.events.pop(key, None)

        provider = self._provider(link["provider"])
        try:
            provider.push(self._refresh_token(link), calendar_id, send, remove, took)
        finally:
            self._update_pushed(link, record)

    def _update_pushed(self, link: Any, change: Callable[[PushedState], None]) -> bool:
        """Apply ``change`` to what is stored now. False, and nothing is
        written, when the person picked another calendar, connected again or
        disconnected since ``link`` was read: that already moved the keys."""
        with self._ctx.state() as state, state.transaction():
            rows = state.sql(
                "SELECT pushed_json FROM calendar_push_links"
                " WHERE user_id = ? AND calendar_id = ? AND connected_at = ?",
                [link["user_id"], link["calendar_id"], link["connected_at"]],
            )
            if not rows:
                return False
            pushed = PushedState.parse(rows[0]["pushed_json"])
            change(pushed)
            state.execute(
                "UPDATE calendar_push_links SET pushed_json = ? WHERE user_id = ?",
                [pushed.dump(), link["user_id"]],
            )
        return True


def _env_box() -> SecretBox | None:
    from stonks.signup.mailer import env_box

    return env_box()
