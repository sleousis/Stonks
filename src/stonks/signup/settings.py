"""``[accounts.signup]``: who may create an account and how (docs/signup.md).

Every key is console-editable (group ``accounts``), so an admin can close
sign-up or tighten the limits without a restart. Secrets never live here:
the captcha secret is ``STONKS_CAPTCHA_SECRET``, SMTP is ``STONKS_SMTP_*``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

__all__ = ["SignupMode", "SignupSettings"]

SignupMode = Literal["open", "approval", "closed"]


class SignupSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: ``open``: anyone may sign up and use the account once the email is
    #: confirmed. ``approval``: an admin approves every new account.
    #: ``closed``: only admins create accounts.
    mode: SignupMode = "open"
    #: Role of a new self-service account. ``admin`` is never allowed.
    default_role: Literal["viewer", "trader"] = "viewer"
    #: ``block`` refuses addresses at known disposable email providers.
    disposable_email: Literal["allow", "block"] = "block"
    #: Email domains always refused.
    blocked_domains: list[str] = Field(default_factory=list)
    #: When not empty, only these email domains may sign up (wins over
    #: every other rule).
    allowed_domains: list[str] = Field(default_factory=list)
    #: Past this many new self-service accounts in a UTC day, new ones wait
    #: for an admin, and admins get one surge alert that day.
    max_new_accounts_per_day: int = Field(default=50, ge=0, le=100_000)
    #: Sign-up attempts from one client IP.
    per_ip_per_hour: int = Field(default=5, ge=1, le=10_000)
    per_ip_per_day: int = Field(default=20, ge=1, le=100_000)
    #: Account emails (confirm, already registered, reset) to one address.
    emails_per_address_per_hour: int = Field(default=3, ge=1, le=1_000)
    emails_per_address_per_day: int = Field(default=10, ge=1, le=10_000)
    #: Lifetime of a confirmation link.
    verify_link_hours: float = Field(default=24.0, gt=0, le=24 * 14)
    #: Lifetime of a password reset link.
    reset_link_minutes: float = Field(default=30.0, gt=0, le=24 * 60)
    #: Accounts whose email was never confirmed are deleted after this.
    unverified_days: int = Field(default=7, ge=1, le=365)
    #: ``none``, ``turnstile`` (Cloudflare) or ``hcaptcha``. The secret is
    #: ``STONKS_CAPTCHA_SECRET`` in the environment.
    captcha: Literal["none", "turnstile", "hcaptcha"] = "none"
    #: The provider's public site key, shown to the browser.
    captcha_site_key: str = Field(default="", max_length=200)
    #: Tell admins about accounts waiting for approval only, or every new one.
    notify_admins: Literal["approval_only", "every_account"] = "approval_only"
    #: Versions of the documents in ``config/legal/``. Raising one makes
    #: everyone accept it again.
    terms_version: int = Field(default=1, ge=1)
    privacy_version: int = Field(default=1, ge=1)
    risk_version: int = Field(default=1, ge=1)
    #: Also ask Have I Been Pwned's range API (k-anonymity, sends the first
    #: five characters of the SHA-1). Off: the bundled list only.
    password_screen_online: bool = False

    @field_validator("default_role", mode="before")
    @classmethod
    def _never_admin(cls, value: object) -> object:
        if isinstance(value, str) and value.strip().lower() == "admin":
            raise ValueError("sign-up can never grant the admin role; use viewer or trader")
        return value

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
