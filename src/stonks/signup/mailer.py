"""``TransactionalMailer``: account emails (REQ-ACCT-SIGNUP-33).

Confirm your email (S1), your account is ready (S2), someone tried to sign
up with your address (S3) and reset your password (S4), plus the security
mails (new device, reset done, second factor reset, account deleted), the
lost second factor request (REQ-ACCT-REG-15), the alert address check
(REQ-NOTIF-MAIL-8) and the invite of a person an admin added
(REQ-UX-HELP-8). They are not notifications: they ignore preferences,
quiet hours and dedupe, and go to email only (REQ-ACCT-REG-18).

:class:`QueuedMailer` writes each one to ``account_emails`` inside the
caller's transaction (so a sign-up and its email commit together), with the
body sealed by ``STONKS_SECRET_KEYS`` because it holds a single-use link.
:func:`deliver_account_emails` sends due rows through the notify email
channel's SMTP transport, retries with backoff, and clears the address and
body once sent. The notify delivery worker calls it on every pass, so it
runs wherever notifications are delivered (``stonks serve`` or the
scheduler).

Links are built from ``STONKS_NOTIFY_PUBLIC_BASE_URL`` only, never from a
request's ``Host`` header. Without it, or without SMTP, :attr:`available`
is False and sign-up falls back to admin approval.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from stonks.i18n import translated
from stonks.i18n.reader import reader_language
from stonks.logging import get_logger
from stonks.security import SecretBox, SecretBoxError
from stonks.store.state import SqliteState

_log = get_logger("stonks.signup.mailer")

EmailPurpose = Literal[
    "verify",
    "already_registered",
    "approved",
    "reset",
    "security",
    "recovery",
    "alert_email",
    "invite",
]
Clock = Callable[[], datetime]

BODY_AAD = "account_emails.body"
MAX_ATTEMPTS = 8
#: Older than any link in an email can live, and it says nothing any more.
MAX_AGE = timedelta(days=14)
_BACKOFF_BASE = 30.0
_BACKOFF_MAX = 3600.0


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


# ---- copy deck S1 to S4 (docs/design/open-signup.md, section 11) ------------------


@dataclass(frozen=True)
class AccountEmail:
    purpose: EmailPurpose
    subject: str
    body: str


def verify_email(name: str, link: str, hours: float) -> AccountEmail:
    return AccountEmail(
        "verify",
        "Confirm your Stonks email",
        f"Hi {name},\n\nConfirm your email to finish creating your account:\n{link}\n\n"
        f"The link works for {_hours(hours)}. If you didn't sign up, ignore this email.\n",
    )


def approved_email(name: str, link: str) -> AccountEmail:
    return AccountEmail(
        "approved",
        "Your Stonks account is ready",
        f"Hi {name},\n\nAn admin approved your account. Sign in:\n{link}\n",
    )


def invite_email(name: str, link: str, hours: float) -> AccountEmail:
    return AccountEmail(
        "invite",
        "You are invited to Stonks",
        f"Hi {name},\n\nAn admin made a Stonks account for you. Choose your password"
        f" to start:\n{link}\n\n"
        f"The link works once, for {_hours(hours)}. If you didn't expect this, ignore this"
        " email.\n",
    )


def already_registered_email(sign_in: str, reset: str) -> AccountEmail:
    return AccountEmail(
        "already_registered",
        "Someone tried to create a Stonks account",
        "Someone tried to create an account with this email. You already have one.\n\n"
        f"Sign in: {sign_in}\nForgot your password? {reset}\n\n"
        "If this wasn't you, ignore this email.\n",
    )


def reset_email(link: str, minutes: float) -> AccountEmail:
    return AccountEmail(
        "reset",
        "Reset your Stonks password",
        f"Use this link to choose a new password:\n{link}\n\n"
        f"It works for {_minutes(minutes)}. If you didn't ask, ignore this email. "
        "Your password stays the same.\n",
    )


def security_email(title: str, body: str, link: str) -> AccountEmail:
    """A security mail (REQ-ACCT-REG-18): sent even when email alerts are
    off, because the person must hear about it."""
    return AccountEmail(
        "security",
        f"Stonks: {title}",
        f"{title}.\n\n{body}\n\nCheck your account: {link}\n\n"
        "You get this security email even when email alerts are off.\n",
    )


def account_deleted_email(name: str) -> AccountEmail:
    return AccountEmail(
        "security",
        "Your Stonks account was deleted",
        f"Hi {name},\n\nYour Stonks account was deleted. Your sign-in, settings and"
        " personal data are gone.\n\nIf you didn't ask for this, contact the person who"
        " runs this Stonks server.\n",
    )


def recovery_email(link: str, hours: float, wait_hours: float) -> AccountEmail:
    return AccountEmail(
        "recovery",
        "Confirm the reset of your Stonks two-step sign-in",
        "Someone asked to reset two-step sign-in on your account, because the"
        " authenticator app and the recovery codes are lost.\n\n"
        f"Confirm with this link to reset two-step sign-in:\n{link}\n\n"
        f"The link works for {_hours(hours)}. After you confirm, the reset waits"
        f" {_hours(wait_hours)}, and you can cancel it from any signed-in session in that"
        " time. If this wasn't you, ignore this email and change your password.\n",
    )


def alert_email_confirm(name: str, link: str, hours: float) -> AccountEmail:
    return AccountEmail(
        "alert_email",
        "Confirm this address for Stonks alerts",
        f"{name} asked Stonks to send alerts to this address.\n\n"
        f"Confirm with this link:\n{link}\n\n"
        f"The link works for {_hours(hours)}. Until then, no alert goes to this address."
        " If you don't know this person, ignore this email and nothing will be sent.\n",
    )


def _hours(hours: float) -> str:
    n = round(hours)
    return "1 hour" if n == 1 else f"{n} hours"


def _minutes(minutes: float) -> str:
    n = round(minutes)
    return "1 minute" if n == 1 else f"{n} minutes"


# ---- the seam ---------------------------------------------------------------------


class TransactionalMailer(ABC):
    @property
    @abstractmethod
    def available(self) -> bool:
        """True when account emails can reach people (SMTP and a public
        base URL are configured)."""

    @property
    @abstractmethod
    def base_url(self) -> str | None:
        """The console's public origin, for links (no trailing slash)."""

    @abstractmethod
    def queue(
        self, state: SqliteState, *, user_id: str | None, to: str, email: AccountEmail
    ) -> None:
        """Queue one email inside the caller's transaction."""

    def link(self, path: str) -> str:
        return f"{self.base_url or ''}{path}"


class QueuedMailer(TransactionalMailer):
    def __init__(
        self,
        *,
        smtp_configured: Callable[[], bool],
        base_url: Callable[[], str | None],
        box: Callable[[], SecretBox | None],
        clock: Clock | None = None,
    ) -> None:
        self._smtp = smtp_configured
        self._base = base_url
        self._box = box
        self._clock = clock or (lambda: datetime.now(UTC))

    @property
    def base_url(self) -> str | None:
        raw = (self._base() or "").strip().rstrip("/")
        return raw if raw.startswith(("https://", "http://")) else None

    @property
    def available(self) -> bool:
        return bool(self._smtp() and self.base_url and self._box() is not None)

    def queue(
        self, state: SqliteState, *, user_id: str | None, to: str, email: AccountEmail
    ) -> None:
        box = self._box()
        if box is None:
            raise RuntimeError("account emails need STONKS_SECRET_KEYS")
        now = _iso(self._clock())
        language = reader_language(state, user_id) if user_id is not None else None
        email = replace(
            email,
            subject=translated("emails", email.subject, language),
            body=translated("emails", email.body, language),
        )
        state.execute(
            "INSERT INTO account_emails (user_id, purpose, to_address, subject, body_sealed,"
            " next_attempt_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                user_id,
                email.purpose,
                to,
                email.subject,
                box.seal(email.body.encode("utf-8"), aad=BODY_AAD).token,
                now,
                now,
            ],
        )


def queue_security_email(
    mailer: TransactionalMailer,
    state: SqliteState,
    user_id: str,
    title: str,
    body: str,
    path: str,
) -> bool:
    """Queue a security email to the account's own address, whatever the
    alert preferences say (REQ-ACCT-REG-18). False when this server can't
    send email or the account has no address. A failure is logged, never
    raised: the change that caused it must stand."""
    try:
        if not mailer.available:
            return False
        rows = state.sql("SELECT email FROM users WHERE id = ? AND deleted_at IS NULL", [user_id])
        if not rows or not rows[0]["email"]:
            return False
        mailer.queue(
            state,
            user_id=user_id,
            to=rows[0]["email"],
            email=security_email(title, body, mailer.link(path)),
        )
        return True
    except Exception as exc:
        _log.error("signup.security_email_failed", error_type=type(exc).__name__)
        return False


def env_box() -> SecretBox | None:
    try:
        return SecretBox.from_env()
    except SecretBoxError:
        return None


def mailer_from_env() -> QueuedMailer:
    """The production mailer over ``STONKS_SMTP_*``,
    ``STONKS_NOTIFY_PUBLIC_BASE_URL`` and ``STONKS_SECRET_KEYS``."""
    from stonks.notify.settings import NotifySettings

    def notify() -> NotifySettings:
        return NotifySettings.from_env()

    return QueuedMailer(
        smtp_configured=lambda: notify().smtp.configured,
        base_url=lambda: notify().outbox.public_base_url,
        box=env_box,
    )


# ---- delivery ---------------------------------------------------------------------


class _Sender(Protocol):
    def send_account_email(self, to: str, subject: str, body: str) -> Any: ...


def deliver_account_emails(
    state: SqliteState,
    sender: _Sender,
    box: SecretBox | None,
    *,
    clock: Clock | None = None,
    batch: int = 10,
    lease_seconds: float = 120.0,
    budget_seconds: float = 10.0,
    stopping: Callable[[], bool] = lambda: False,
    timer: Callable[[], float] = time.monotonic,
) -> int:
    """Send due account emails. Returns how many were attempted.

    Trade alerts wait for this, so one call is short: at most ``batch``
    emails, none started after ``budget_seconds``, none once ``stopping``
    says so, and none after the mail server did not answer. The rest stay
    due for the next call.

    Each email is claimed right before it is sent, under a lease like a
    notification delivery's: a row left in ``sending`` by a stopped process
    is due again when its lease is over. The lost send counts as an attempt,
    so an email that brings the process down is not tried for ever."""
    if box is None:
        return 0
    clock = clock or (lambda: datetime.now(UTC))
    due = state.sql(
        f"SELECT id FROM account_emails WHERE {_DUE} ORDER BY id LIMIT ?", [_iso(clock()), batch]
    )
    done = 0
    ends = timer() + budget_seconds
    for found in due:
        if stopping() or timer() >= ends:
            break
        row = _claim(state, found["id"], clock(), lease_seconds)
        if row is None:  # another worker has it
            continue
        done += 1
        if not _send(state, sender, box, row, clock):
            break
    if done:
        _log.info("signup.account_emails_sent", count=done)
    return done


#: A row a worker may take: queued, or claimed by one whose lease ran out.
_DUE = "status IN ('pending', 'failed', 'sending') AND next_attempt_at <= ?"


def _claim(state: SqliteState, row_id: int, now: datetime, lease_seconds: float) -> Any | None:
    cur = state.execute(
        "UPDATE account_emails SET attempts = attempts + (status = 'sending'),"
        f" status = 'sending', next_attempt_at = ? WHERE id = ? AND {_DUE} RETURNING *",
        [_iso(now + timedelta(seconds=lease_seconds)), row_id, _iso(now)],
    )
    rows = cur.fetchall()
    return rows[0] if rows else None


def _send(state: SqliteState, sender: _Sender, box: SecretBox, row: Any, clock: Clock) -> bool:
    """Send one claimed row and store how it went. False when the mail
    server is down, so the next email would only wait for it as well."""
    if clock() - datetime.fromisoformat(row["created_at"]) > MAX_AGE:
        _finish(state, row, "dead", clock(), "too old to send")
        return True
    if int(row["attempts"]) >= MAX_ATTEMPTS:
        _finish(state, row, "dead", clock(), "the send never finished")
        return True
    try:
        body = box.open(row["body_sealed"] or "", aad=BODY_AAD).decode("utf-8")
    except SecretBoxError:
        _finish(state, row, "dead", clock(), "the body cannot be opened")
        return True
    try:
        result = sender.send_account_email(row["to_address"] or "", row["subject"], body)
        outcome, error, down = result.outcome, result.error, result.server_down
    except Exception as exc:  # only the type: the text may hold the address
        _log.error("signup.account_email_failed", error_type=type(exc).__name__)
        outcome, error, down = "retry", type(exc).__name__, False
    if outcome == "sent":
        _finish(state, row, "sent", clock(), None)
    elif outcome == "retry" and int(row["attempts"]) + 1 < MAX_ATTEMPTS:
        delay = min(_BACKOFF_MAX, _BACKOFF_BASE * 2 ** int(row["attempts"]))
        state.execute(
            "UPDATE account_emails SET status = 'failed', attempts = attempts + 1,"
            f" next_attempt_at = ?, last_error = ? WHERE {_MINE}",
            [_iso(clock() + timedelta(seconds=delay)), (error or "")[:500], *_mine(row)],
        )
    else:
        _finish(state, row, "dead", clock(), error)
    return not down


#: The row while this worker's claim holds: another worker's has a later lease.
_MINE = "id = ? AND status = 'sending' AND next_attempt_at = ?"


def _mine(row: Any) -> list[object]:
    return [row["id"], row["next_attempt_at"]]


def _finish(state: SqliteState, row: Any, status: str, at: datetime, error: str | None) -> None:
    """``sent`` or ``dead``: the address and the sealed body go, the row
    stays as a record without personal data."""
    state.execute(
        "UPDATE account_emails SET status = ?, attempts = attempts + 1, sent_at = ?,"
        f" last_error = ?, to_address = NULL, body_sealed = NULL WHERE {_MINE}",
        [status, _iso(at) if status == "sent" else None, (error or "")[:500] or None, *_mine(row)],
    )
