"""An alert address other than the account's (REQ-NOTIF-MAIL-8).

A person may send alert emails to another mailbox. Stonks first mails that
address a single-use link, and no alert goes there until someone who reads
it confirms. Until then alerts keep going to the address in use (the
account's own, or an earlier confirmed one), so nobody can point Stonks
mail at a stranger.

The link is an ``alert_email`` account token (32 random bytes, stored as
SHA-256, used once) and the mail is an ``alert_email`` account email, so
it rides the same queue as the sign-up mails.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from stonks.accounts import AuditLog, NotFound, UserRepository
from stonks.accounts.users import normalize_email
from stonks.app.errors import FieldError, RateLimitedError
from stonks.core.clock import SYSTEM_CLOCK
from stonks.notify.prefs import PreferenceStore
from stonks.signup import mailer as mails
from stonks.signup.email_policy import EmailRejected, check_syntax
from stonks.signup.errors import EmailUnavailable, LinkRefused
from stonks.signup.mailer import TransactionalMailer
from stonks.signup.tokens import AccountTokens, LinkError
from stonks.store.state import SqliteState

Clock = Callable[[], datetime]

#: How long the confirmation link works.
LINK_HOURS = 24.0
#: Links one person may have mailed to other addresses in an hour, so the
#: confirmation itself can't be used to flood a stranger.
LINKS_PER_HOUR = 5
#: The console page the link opens (the token rides in the fragment).
CONFIRM_PATH = "/alert-email/confirm#t="


@dataclass(frozen=True)
class AlertEmailStatus:
    #: Where alert emails go now.
    in_use: str | None
    #: The account's own address.
    account: str | None
    #: An address that waits for its confirmation link.
    pending: str | None

    @property
    def custom(self) -> bool:
        return self.in_use is not None and self.in_use != self.account


class AlertEmailAddresses:
    def __init__(
        self,
        state: SqliteState,
        mailer: TransactionalMailer | None = None,
        *,
        clock: Clock | None = None,
    ) -> None:
        self._state = state
        self._mailer = mailer
        self._clock = clock or (lambda: SYSTEM_CLOCK.now())

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)

    def status(self, user_id: str) -> AlertEmailStatus:
        store = PreferenceStore(self._state)
        s = store.settings(user_id)
        account = self._account(user_id)
        return AlertEmailStatus(
            in_use=s.alert_email or account, account=account, pending=s.alert_email_pending
        )

    def request(self, user_id: str, address: str, *, actor: str) -> AlertEmailStatus:
        """Use ``address`` for alerts once its link is confirmed. The
        account's own address needs no link and takes effect at once."""
        try:
            wanted = check_syntax(normalize_email(address or ""))
        except EmailRejected as exc:
            raise FieldError("address", exc.code, str(exc)) from None
        store = PreferenceStore(self._state)
        account = self._account(user_id)
        if account is not None and wanted == account:
            return self.clear(user_id, actor=actor)
        mailer = self._mailer
        if mailer is None or not mailer.available:
            raise EmailUnavailable()
        tokens = AccountTokens(self._state, clock=self._clock)
        since = self._now() - timedelta(hours=1)
        if tokens.issued_since(user_id, "alert_email", since) >= LINKS_PER_HOUR:
            raise RateLimitedError(
                "too many confirmation links, try again in an hour", retry_after=3600
            )
        name = self._name(user_id)
        with self._state.transaction():
            store.set_alert_email_pending(user_id, wanted, now=self._now())
            token = tokens.issue(user_id, "alert_email", timedelta(hours=LINK_HOURS))
            mailer.queue(
                self._state,
                user_id=user_id,
                to=wanted,
                email=mails.alert_email_confirm(
                    name, mailer.link(CONFIRM_PATH + token), LINK_HOURS
                ),
            )
            AuditLog(self._state).record(actor, "notify.alert_email.requested", "user", user_id)
        return self.status(user_id)

    def confirm(self, token: str, *, ip: str | None = None) -> None:
        """Spend the link: the waiting address becomes the alert address.
        Needs no session: the link proves the mailbox, and nothing else
        changes."""
        with self._state.transaction():
            try:
                spent = AccountTokens(self._state, clock=self._clock).spend(token, "alert_email")
            except LinkError as exc:
                raise LinkRefused(exc.code) from None
            address = PreferenceStore(self._state).confirm_alert_email(
                spent.user_id, now=self._now()
            )
            if address is None:
                raise LinkRefused("link_invalid")
            AuditLog(self._state).record(
                f"user:{spent.user_id}",
                "notify.alert_email.confirmed",
                "user",
                spent.user_id,
                ip=ip,
            )

    def clear(self, user_id: str, *, actor: str) -> AlertEmailStatus:
        """Alerts go to the account address again; open links die."""
        with self._state.transaction():
            PreferenceStore(self._state).clear_alert_email(user_id, now=self._now())
            AccountTokens(self._state, clock=self._clock).revoke_all(user_id, "alert_email")
            AuditLog(self._state).record(actor, "notify.alert_email.cleared", "user", user_id)
        return self.status(user_id)

    def _account(self, user_id: str) -> str | None:
        try:
            return UserRepository(self._state).get(user_id).email
        except NotFound:
            return None

    def _name(self, user_id: str) -> str:
        try:
            return UserRepository(self._state).get(user_id).display_name
        except NotFound:
            return "Someone"
