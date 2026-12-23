"""``[accounts.signup]``: who may create an account and how (docs/signup.md).

Every key is console-editable (group ``accounts``), so an admin can close
sign-up or tighten the limits without a restart. Secrets never live here:
the captcha secret is ``STONKS_CAPTCHA_SECRET``, SMTP is ``STONKS_SMTP_*``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

__all__ = ["SignupMode", "SignupSettings", "effective_mode"]

SignupMode = Literal["open", "approval", "closed"]


class SignupSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: ``open``: anyone may sign up and use the account once the email is
    #: confirmed. ``approval``: an admin approves every new account.
    #: ``closed``: only admins create accounts. Unset (the default): Open
    #: when HTTPS and email work, Approval otherwise (Owner S5). Open is
    #: never in force without both: it reads as Approval then
    #: (:func:`effective_mode`).
    mode: SignupMode | None = None
    #: Role of a new self-service account. ``admin`` is never allowed.
    #: Trader (Owner S1): paper, the lab and screens at once; real money
    #: stays locked behind the account checks
    #: (``accounts/real_money.py``).
    default_role: Literal["viewer", "trader"] = "trader"
    #: ``block`` refuses addresses at known disposable email providers.
    #: Off by default (Owner S7: a family install reached over Tailscale).
    disposable_email: Literal["allow", "block"] = "allow"
    #: Email domains always refused.
    blocked_domains: list[str] = Field(default_factory=list)
    #: When not empty, only these email domains may sign up (wins over
    #: every other rule).
    allowed_domains: list[str] = Field(default_factory=list)
    #: Past this many new self-service accounts in a UTC day, new ones wait
    #: for an admin, and admins get one surge alert that day. ``None``: no
    #: cap (the default, Owner S7).
    max_new_accounts_per_day: int | None = Field(default=None, ge=0, le=100_000)
    #: Past this many new self-service accounts in any 24 hours, admins get
    #: one high-urgency alert that day (REQ-ACCT-REG-14). It only warns: no
    #: account waits for it. ``None``: no alert.
    alert_per_day: int | None = Field(default=50, ge=1, le=100_000)
    #: Sign-up attempts from one client IP. ``None``: no limit (the
    #: default, Owner S7).
    per_ip_per_hour: int | None = Field(default=None, ge=1, le=10_000)
    per_ip_per_day: int | None = Field(default=None, ge=1, le=100_000)
    #: Account emails (confirm, already registered, reset) to one address.
    #: ``None``: no limit (the default, Owner S7).
    emails_per_address_per_hour: int | None = Field(default=None, ge=1, le=1_000)
    emails_per_address_per_day: int | None = Field(default=None, ge=1, le=10_000)
    #: Lifetime of a confirmation link.
    verify_link_hours: float = Field(default=24.0, gt=0, le=24 * 14)
    #: New confirmation links one account may ask for in an hour with
    #: Resend (REQ-ACCT-REG-2). Past it the answer stays the same and no
    #: link is sent.
    resend_per_hour: int = Field(default=5, ge=1, le=100)
    #: Lifetime of a password reset link.
    reset_link_minutes: float = Field(default=30.0, gt=0, le=24 * 60)
    #: Lifetime of the link that invites a person an admin added
    #: (REQ-UX-HELP-8).
    invite_link_hours: float = Field(default=72.0, gt=0, le=24 * 14)
    #: Lifetime of the link that confirms a request to reset a lost second
    #: factor (REQ-ACCT-REG-15).
    recovery_link_hours: float = Field(default=24.0, gt=0, le=24 * 7)
    #: After that link, the reset waits this long. Any signed-in session
    #: may cancel it in that time.
    recovery_wait_hours: float = Field(default=72.0, ge=24, le=24 * 30)
    #: Accounts whose email was never confirmed are deleted after this.
    unverified_days: int = Field(default=7, ge=1, le=365)
    #: ``none`` or ``turnstile`` (Cloudflare). The secret is
    #: ``STONKS_CAPTCHA_SECRET`` in the environment. Only a provider that
    #: never shows a puzzle belongs here (REQ-QUAL-A11Y-7, WCAG 3.3.8).
    captcha: Literal["none", "turnstile"] = "none"
    #: The provider's public site key, shown to the browser.
    captcha_site_key: str = Field(default="", max_length=200)
    #: Tell admins about accounts waiting for approval only, or every new one.
    notify_admins: Literal["approval_only", "every_account"] = "approval_only"
    #: Versions of the documents in ``config/legal/``. Raising one makes
    #: everyone accept it again.
    terms_version: int = Field(default=1, ge=1)
    privacy_version: int = Field(default=1, ge=1)
    risk_version: int = Field(default=1, ge=1)
    #: Who to write to about Stonks or personal data, shown on the public
    #: contact page (REQ-QUAL-COMP-7, REQ-QUAL-PRIV-1). Private to each
    #: install (Owner QUAL9): set it in System settings, never in the
    #: repository. Empty: the page says none is set.
    contact_email: str | None = Field(default=None, max_length=254)
    #: Also ask Have I Been Pwned's range API (k-anonymity, sends the first
    #: five characters of the SHA-1). Off: the bundled list only.
    password_screen_online: bool = False

    @field_validator("default_role", mode="before")
    @classmethod
    def _never_admin(cls, value: object) -> object:
        if isinstance(value, str) and value.strip().lower() == "admin":
            raise ValueError("sign-up can never grant the admin role; use viewer or trader")
        return value

    @field_validator("contact_email")
    @classmethod
    def _contact(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        from email_validator import EmailNotValidError, validate_email

        try:
            return validate_email(value.strip(), check_deliverability=False).normalized
        except EmailNotValidError:
            raise ValueError("enter an email address like name@example.com") from None

    @field_validator("blocked_domains", "allowed_domains")
    @classmethod
    def _domains(cls, value: list[str]) -> list[str]:
        out: list[str] = []
        for raw in value:
            item = raw.strip().lower().lstrip("@")
            if not item:
                continue
            if any(ch in item for ch in " /:@") or "." not in item:
                raise ValueError(f"{raw!r} is not an email domain like example.com")
            out.append(item)
        return sorted(set(out))

    @property
    def versions(self) -> dict[str, int]:
        """The current version of each legal document."""
        return {
            "terms": self.terms_version,
            "privacy": self.privacy_version,
            "risk": self.risk_version,
        }


def effective_mode(mode: SignupMode | None, *, https: bool, email: bool) -> SignupMode:
    """The sign-up mode in force (REQ-ACCT-REG-13, Owner S5).

    Closed and Approval are taken as set. Open needs HTTPS and working
    email: without both it reads as Approval, so a stranger never gets an
    account no one checked. Unset starts Open when both work, Approval
    otherwise."""
    if mode in ("closed", "approval"):
        return mode
    return "open" if https and email else "approval"
