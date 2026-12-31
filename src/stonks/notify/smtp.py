"""Email channel over SMTP (stdlib ``smtplib``): an optional fallback in v1.

Off unless ``STONKS_SMTP_HOST`` and ``STONKS_SMTP_FROM`` are set, and off by
default per user; it is used for ``high`` urgency when the user has no
working push device, or wherever the user turns it on. Mail is plain text
with the same minimal content as a push (title, one line, link), because
mail relays see it too. The SMTP password is never logged.

Alert mail carries ``List-Unsubscribe`` and ``List-Unsubscribe-Post``, so a
mail client can turn email off for that category in one click
(:mod:`stonks.notify.unsubscribe`).
"""

from __future__ import annotations

import re
import smtplib
import ssl
from collections.abc import Callable
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formatdate, make_msgid
from typing import Any

from stonks.ingest.redact import redact_secrets
from stonks.notify.channels import Channel, DeliveryResult, register_channel
from stonks.notify.events import Message, clean_text
from stonks.notify.settings import NotifySettings, SmtpSettings
from stonks.notify.unsubscribe import UnsubscribeLinks
from stonks.store.state import SqliteState

#: RFC 5322 allows 998 characters a line. The default 78 would turn the long
#: unsubscribe address into encoded words, which mail clients cannot follow.
_LONG_HEADERS = SMTP_POLICY.clone(max_line_length=998)

#: The same rules with UTF-8 headers, for a mailbox name outside ASCII.
_UTF8_HEADERS = _LONG_HEADERS.clone(utf8=True)

_EMAIL = re.compile(r"^[^@\s<>,;\"]+@[^@\s<>,;\"]+\.[^@\s<>,;\"]+$")
_ANY_EMAIL = re.compile(r"[^@\s<>,;:'\"(){}\[\]]+@[^@\s<>,;:'\"(){}\[\]]+")


def envelope_address(address: str) -> str:
    """The form an address goes out in (REQ-QUAL-I18N-8). An ASCII mailbox
    name at a domain outside ASCII (``anna@bücher.de``) goes to the
    domain's ASCII form (``anna@xn--bcher-kva.de``), which every mail server
    takes. A mailbox name outside ASCII stays as it is and needs a server
    with UTF-8 mail (SMTPUTF8)."""
    from email_validator import EmailNotValidError, validate_email

    if address.isascii():
        return address
    try:
        checked = validate_email(address, check_deliverability=False)
    except EmailNotValidError:
        return address
    return checked.ascii_email or address


def _check_address(address: str) -> None:
    """Raise ``ValueError`` for an address that is not one plain mailbox.
    The stdlib parser refuses any mailbox name outside ASCII, so such an
    address is held to ``_EMAIL`` (no spaces, brackets or line breaks)."""
    if address.isascii():
        Address(addr_spec=address)
    elif not _EMAIL.match(address):
        raise ValueError("not one mailbox")


def _policy_for(address: str) -> Any:
    return _LONG_HEADERS if address.isascii() else _UTF8_HEADERS


class _NoUtf8MailError(Exception):
    """A mailbox name outside ASCII and a server without UTF-8 mail: trying
    again cannot help. A server without STARTTLS or a sign-in raises the same
    smtplib error earlier. That is a setting to fix, so it is tried again."""


@register_channel("email")
class EmailChannel(Channel):
    fallback = True

    def __init__(
        self,
        settings: SmtpSettings,
        *,
        base_url: str | None = None,
        unsubscribe: UnsubscribeLinks | None = None,
        smtp_factory: Callable[..., Any] = smtplib.SMTP,
        ssl_factory: Callable[..., Any] = smtplib.SMTP_SSL,
    ) -> None:
        if not settings.configured:
            raise ValueError("email needs STONKS_SMTP_HOST and STONKS_SMTP_FROM")
        self._s = settings
        self._password = settings.password.get_secret_value() if settings.password else None
        self._base_url = (base_url or "").rstrip("/")
        self._unsubscribe = unsubscribe
        self._smtp_factory = smtp_factory
        self._ssl_factory = ssl_factory

    def __repr__(self) -> str:
        return f"EmailChannel(host={self._s.host!r}, port={self._s.port})"

    @classmethod
    def from_settings(cls, settings: NotifySettings) -> EmailChannel | None:
        if not settings.smtp.configured:
            return None
        base_url = settings.outbox.public_base_url
        return cls(
            settings.smtp, base_url=base_url, unsubscribe=UnsubscribeLinks.from_env(base_url)
        )

    def resolve(self, state: SqliteState, user_id: str, target_id: str) -> str | None:
        """The confirmed alert address, else the account address. An address
        that waits for its confirmation link gets nothing (REQ-NOTIF-MAIL-8)."""
        from stonks.notify.prefs import PreferenceStore

        return PreferenceStore(state).alert_address(user_id)

    def _compose(self, message: Message, recipient: str) -> EmailMessage:
        msg = EmailMessage(policy=_policy_for(recipient))
        msg["From"] = self._s.sender
        msg["To"] = recipient
        msg["Subject"] = clean_text(f"[Stonks] {message.title}", 120)
        msg["Date"] = formatdate(localtime=False)
        msg["Message-ID"] = make_msgid(domain="stonks")
        if message.urgency == "high":
            msg["X-Priority"] = "1"
        unsubscribe = (
            self._unsubscribe.url(message.user_id, message.categories)
            if self._unsubscribe is not None
            else None
        )
        if unsubscribe:
            msg["List-Unsubscribe"] = f"<{unsubscribe}>"
            msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        lines = [message.title, "", message.body] if message.body else [message.title]
        if message.deep_link:
            lines += ["", f"{message.words('Open')}: {self._base_url}{message.open_link}"]
        lines += ["", message.words("You get this because email notifications are on in Stonks.")]
        msg.set_content("\n".join(lines))
        return msg

    def send(self, message: Message, target: str) -> DeliveryResult:
        if not isinstance(target, str) or not _EMAIL.match(target):
            return DeliveryResult.dead("the user's email address is not valid")
        try:
            target = envelope_address(target)
            _check_address(target)
            msg = self._compose(message, target)
        except (ValueError, IndexError) as exc:
            return DeliveryResult.dead(self.redact(f"{type(exc).__name__}: {exc}"))
        return self._send_message(msg)

    def send_account_email(self, to: str, subject: str, body: str) -> DeliveryResult:
        """An account email (confirm, reset, approved, already registered):
        plain text written by ``stonks.signup.mailer``, which may hold a
        full link. Not a notification, so no preferences or footer."""
        if not isinstance(to, str) or not _EMAIL.match(to):
            return DeliveryResult.dead("the email address is not valid")
        try:
            to = envelope_address(to)
            _check_address(to)
            msg = EmailMessage(policy=_policy_for(to))
            msg["From"] = self._s.sender
            msg["To"] = to
            msg["Subject"] = clean_text(subject, 120)
            msg["Date"] = formatdate(localtime=False)
            msg["Message-ID"] = make_msgid(domain="stonks")
            msg.set_content(body)
        except (ValueError, IndexError) as exc:
            return DeliveryResult.dead(self.redact(f"{type(exc).__name__}: {exc}"))
        return self._send_message(msg)

    def _send_message(self, msg: EmailMessage) -> DeliveryResult:
        try:
            self._deliver(msg)
        except _NoUtf8MailError:
            return DeliveryResult.dead("the mail server cannot send to this address")
        except smtplib.SMTPRecipientsRefused as exc:
            return DeliveryResult.dead(self.redact(f"recipient refused: {exc}"))
        except smtplib.SMTPAuthenticationError as exc:
            return DeliveryResult.retry(
                self.redact(f"SMTP authentication failed ({exc.smtp_code})")
            )
        except smtplib.SMTPResponseException as exc:
            error = self.redact(f"SMTP {exc.smtp_code}: {exc.smtp_error!r}")
            if 500 <= exc.smtp_code < 600:
                return DeliveryResult.dead(error)
            return DeliveryResult.retry(error)
        except (smtplib.SMTPException, OSError) as exc:
            return DeliveryResult.retry(self.redact(f"{type(exc).__name__}: {exc}"))
        return DeliveryResult.sent()

    def _deliver(self, msg: EmailMessage) -> None:
        s = self._s
        context = ssl.create_default_context()
        if s.security == "ssl":
            client = self._ssl_factory(s.host, s.port, timeout=s.timeout_seconds, context=context)
        else:
            client = self._smtp_factory(s.host, s.port, timeout=s.timeout_seconds)
        with client as smtp:
            if s.security == "starttls":
                smtp.starttls(context=context)
            if s.username and self._password:
                smtp.login(s.username, self._password)
            try:
                smtp.send_message(msg)
            except smtplib.SMTPNotSupportedError as exc:
                raise _NoUtf8MailError from exc

    def redact(self, text: str, target: Any = None) -> str:
        """Scrub the SMTP password and every email address: servers echo
        the recipient in errors, and logs carry user ids, not addresses."""
        text = redact_secrets(text, [self._password] if self._password else [])
        return _ANY_EMAIL.sub("<address>", text)
