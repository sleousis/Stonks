"""The people portal's service (REQ-ACCT-PPL): who needs attention, one
person's page and the fixes that are not account changes. Admins only.

It holds no account rule of its own. Signing out and unlocking live in
:class:`~stonks.auth.service.AuthService`, the confirmation email in
:class:`~stonks.signup.service.SignupService`, the test in
:class:`~stonks.app.notifications.NotificationsAppService`."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from stonks.accounts import AuditLog, Scope, User
from stonks.accounts.users import normalize_email
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError
from stonks.app.notifications import NotificationsAppService
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.auth.service import AuthService
from stonks.notify.channels import build_channels
from stonks.people import facts
from stonks.people.base import CheckContext, Finding, Person
from stonks.people.registry import run_checks
from stonks.signup.service import SignupService
from stonks.store.state import SqliteState


@dataclass(frozen=True)
class Attention:
    """One person with something to fix."""

    user_id: str
    problems: int
    #: One of them keeps the person from signing in.
    blocked: bool


@dataclass(frozen=True)
class PersonPage:
    user: User
    mfa_enrolled: bool
    problems: list[Finding]
    #: Health checks that could not run.
    checks_failed: int
    sign_ins: list[facts.SignInFact]
    failed_tries: int
    failed_jobs: list[facts.FailedJobFact]
    channels: list[facts.ChannelFact]
    connections: list[facts.ConnectionFact]
    window_days: int


class PeopleService:
    def __init__(
        self,
        context: AppContext,
        *,
        auth: AuthService,
        signup: SignupService,
        notifications: NotificationsAppService,
    ) -> None:
        self._ctx = context
        self._auth = auth
        self._signup = signup
        self._notifications = notifications

    def _checks(self, state: SqliteState) -> CheckContext:
        return CheckContext(
            state=state,
            now=datetime.now(UTC),
            settings=self._ctx.settings.accounts.people,
            auth=self._auth.settings,
            consent_versions=self._auth.consent_versions(),
            channels=build_channels(self._notifications.settings),
            email_works=self._signup.mailer.available,
        )

    def attention(self, principal: Principal, *, ip: str | None = None) -> list[Attention]:
        """Everyone with a problem to fix, those who cannot sign in first.
        Notes do not count. Each read is audited (REQ-ACCT-TEN-7)."""
        listed = self._auth.list_users(principal, ip=ip, what="attention")
        people = [Person(i.user, i.mfa_enrolled, i.invited) for i in listed]
        with self._ctx.state() as state:
            health = run_checks(self._checks(state), people)
        out = []
        for user_id, findings in health.findings.items():
            levels = [f.problem.level for f in findings if f.problem.level != "note"]
            if levels:
                out.append(Attention(user_id, len(levels), "blocked" in levels))
        return sorted(out, key=lambda a: (not a.blocked, -a.problems, a.user_id))

    def open(self, principal: Principal, user_id: str, *, ip: str | None = None) -> PersonPage:
        """One person's page. Each call writes a ``people.opened`` row."""
        person = self._person(principal, user_id)
        with self._ctx.state() as state:
            AuditLog(state).record(principal.actor, "people.opened", "user", user_id, ip=ip)
            ctx = self._checks(state)
            health = run_checks(ctx, [person])
            limit = ctx.settings.rows
            return PersonPage(
                user=person.user,
                mfa_enrolled=person.mfa_enrolled,
                problems=health.findings.get(user_id, []),
                checks_failed=len(health.failed),
                sign_ins=facts.sign_ins(state, ctx.auth, ctx.now, user_id, limit=limit),
                failed_tries=facts.failed_tries(
                    state, normalize_email(person.user.email or user_id), ctx.since
                ),
                failed_jobs=facts.failed_jobs(state, user_id, ctx.since, limit=limit),
                channels=facts.channel_facts(state, ctx.channels, user_id, ctx.since),
                connections=facts.connection_facts(state, user_id),
                window_days=ctx.settings.window_days,
            )

    def send_test(self, principal: Principal, user_id: str, *, ip: str | None = None) -> int:
        """Send the person a test notification. Returns how many devices
        and addresses it went out to."""
        require(principal, Permission.USERS_SUPPORT)
        person = self._person(principal, user_id)
        if person.user.status != "active":
            raise ConflictError("this account is disabled, so nothing is sent to it")
        sent = self._notifications.send_test(Scope.for_user(person.user), by_admin=True)
        with self._ctx.state() as state:
            AuditLog(state).record(
                principal.actor, "people.test_notification", "user", user_id, ip=ip
            )
        return sent.deliveries

    def _person(self, principal: Principal, user_id: str) -> Person:
        require(principal, Permission.USERS_READ)
        try:
            info = self._auth.sign_in_info_for(user_id)
        except NotFoundError:
            raise NotFoundError("this account no longer exists") from None
        return Person(info.user, info.mfa_enrolled, info.invited)
