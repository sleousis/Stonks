"""Typed rows and vocabularies of the accounts data model (roadmap 15.2).

See ``docs/design/accounts-and-modes.md`` and migration ``010_accounts.sql``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal

#: The admin and portfolio every pre-accounts install is migrated to.
DEFAULT_OWNER_ID = "usr_owner"
DEFAULT_PORTFOLIO_ID = "pf_default"

#: Trading days a subscription must complete in paper mode, without breaking
#: its risk limits, before it may switch to auto (decision 2026-09-26).
MIN_PAPER_DAYS_FOR_AUTO = 20
#: Largest subscription weight (a share of the book's risk budget, BE-41).
MAX_WEIGHT = 100.0

UserKind = Literal["human", "service"]
UserStatus = Literal["active", "disabled"]
#: The console language a person picked (REQ-QUAL-I18N-9).
UiLanguage = Literal["en", "el"]
#: A BCP 47 locale tag for figures and dates (REQ-QUAL-I18N-4): a language
#: of 2 or 3 letters, then optional script, region and variant parts.
NUMBER_LOCALE = re.compile(
    r"^[A-Za-z]{2,3}(?:-[A-Za-z]{4})?(?:-(?:[A-Za-z]{2}|\d{3}))?(?:-[A-Za-z\d]{5,8})*$"
)
NUMBER_LOCALE_MAX = 35
#: Who created the account: an admin (or the shell), or the person (sign-up).
UserOrigin = Literal["admin", "self"]
#: ``None``: no approval needed. See ``docs/design/open-signup.md``.
UserApproval = Literal["pending", "approved"]
#: Why a self-service account waits for an admin (``users.approval_reason``).
ApprovalReason = Literal["mode", "cap", "no_email"]
#: What :func:`sign_in_gate` decides for a correct password.
SignInGate = Literal["ok", "verify_email", "awaiting_approval", "refused"]
PortfolioKind = Literal["simulated", "broker"]
PortfolioStatus = Literal["active", "paused", "archived"]


class Role(StrEnum):
    VIEWER = "viewer"
    TRADER = "trader"
    ADMIN = "admin"
    #: The person who can stop all trading while the owner is away, and
    #: nothing else (REQ-OPS-ABS-2, Owner OPS12).
    DEPUTY = "deputy"

    @property
    def can_trade(self) -> bool:
        return self in (Role.TRADER, Role.ADMIN)

    @property
    def is_admin(self) -> bool:
        return self is Role.ADMIN

    @property
    def can_stop_all(self) -> bool:
        """May stop trading in every portfolio."""
        return self in (Role.ADMIN, Role.DEPUTY)


def stored_role(role: Role | str) -> tuple[str, int]:
    """``(users.role, users.is_deputy)`` for ``role``. A deputy is stored as
    a viewer with a flag, so a query that reads ``role`` alone sees the role
    with the fewest rights (migration ``135_deputy_role.sql``)."""
    role = Role(role)
    return (Role.VIEWER.value, 1) if role is Role.DEPUTY else (role.value, 0)


def role_of_row(row: Any) -> Role:
    """The role in a ``users`` row that has ``role`` and ``is_deputy``."""
    keys = row.keys() if hasattr(row, "keys") else ()
    if "is_deputy" in keys and row["is_deputy"]:
        return Role.DEPUTY
    return Role(row["role"])


class Mode(StrEnum):
    """How a subscription acts on its strategy's signals. The ladder runs
    notify, paper, approve, auto. ``approve`` is optional (roadmap 19.8):
    the tick decides and every order waits for a person."""

    NOTIFY = "notify"
    PAPER = "paper"
    APPROVE = "approve"
    AUTO = "auto"

    @property
    def needs_portfolio(self) -> bool:
        return self is not Mode.NOTIFY

    @property
    def places_orders(self) -> bool:
        return self is not Mode.NOTIFY

    @property
    def trades_live(self) -> bool:
        """Orders go to the broker account (approve and auto). Switching to
        one passes the auto checklist."""
        return self in (Mode.APPROVE, Mode.AUTO)

    @property
    def needs_approval(self) -> bool:
        """Every order of this mode waits for a person (an order ticket)."""
        return self is Mode.APPROVE


class AccountsError(ValueError):
    """An accounts rule was broken (bad mode change, bad input, ...)."""


class NotFound(LookupError):
    """The row doesn't exist *or* the principal may not see it. Both read the
    same, so ids never leak (HTTP 404, never 403)."""


class AlreadyFollowing(AccountsError):
    """The portfolio (or, for a follow with no portfolio, the person)
    already follows the strategy; ``subscription_id`` is that follow."""

    def __init__(self, message: str, subscription_id: str) -> None:
        super().__init__(message)
        self.subscription_id = subscription_id


class AutoGateRefused(AccountsError):
    """A switch to auto failed the checklist; ``reasons`` lists each failure."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("auto mode refused: " + "; ".join(reasons))
        self.reasons = list(reasons)


@dataclass(frozen=True)
class User:
    id: str
    kind: UserKind
    email: str | None
    display_name: str
    role: Role
    status: UserStatus
    timezone: str
    created_at: str
    last_login_at: str | None
    origin: UserOrigin = "admin"
    email_verified_at: str | None = None
    approval: UserApproval | None = None
    approval_reason: ApprovalReason | None = None
    approved_by: str | None = None
    approved_at: str | None = None
    deleted_at: str | None = None
    #: The console language this person picked; None follows the browser.
    language: UiLanguage | None = None
    #: The region format for figures and dates this person picked (a BCP 47
    #: tag such as ``de-DE``); None follows the browser.
    number_locale: str | None = None
    #: When ``timezone`` was set; None: never, so it is only the default.
    timezone_set_at: str | None = None

    @property
    def deleted(self) -> bool:
        return self.deleted_at is not None

    @property
    def needs_email_confirm(self) -> bool:
        """A self-service account whose mailbox nobody proved yet. Only an
        account made while the server could send no email skips this: an
        admin's approval stands in for the email there."""
        return (
            self.origin == "self"
            and self.email_verified_at is None
            and self.approval_reason != "no_email"
        )

    @classmethod
    def from_row(cls, row: Any) -> User:
        keys = row.keys() if hasattr(row, "keys") else ()
        extra = {
            name: row[name]
            for name in (
                "origin",
                "email_verified_at",
                "approval",
                "approval_reason",
                "approved_by",
                "approved_at",
                "deleted_at",
                "language",
                "number_locale",
                "timezone_set_at",
            )
            if name in keys
        }
        return cls(
            id=row["id"],
            kind=row["kind"],
            email=row["email"],
            display_name=row["display_name"],
            role=role_of_row(row),
            status=row["status"],
            timezone=row["timezone"],
            created_at=row["created_at"],
            last_login_at=row["last_login_at"],
            **extra,
        )


def sign_in_gate(user: User) -> SignInGate:
    """The one place that decides whether a person with a correct password
    may sign in. ``refused`` (disabled, deleted, a service account) reads as
    a wrong password to the caller; the other two codes are shown only
    after a correct password, so they reveal nothing to anyone else."""
    if user.kind != "human" or user.status != "active" or user.deleted:
        return "refused"
    # The email first: it is the step the person can take now. An account
    # held by the daily cap needs both the email and an admin.
    if user.needs_email_confirm:
        return "verify_email"
    if user.approval == "pending":
        return "awaiting_approval"
    return "ok"


@dataclass(frozen=True)
class Portfolio:
    """A book of money owned by one user. Named ``Portfolio`` in the accounts
    namespace; the positions-and-cash value object stays ``core.types.Portfolio``."""

    id: str
    owner_id: str
    name: str
    kind: PortfolioKind
    broker_connection_id: str | None
    external_account_id: str | None
    base_currency: str
    initial_cash: float | None
    allow_short: bool
    universe: tuple[str, ...] | None
    risk_policy: dict[str, Any]
    construction: dict[str, Any]
    status: PortfolioStatus
    created_at: str

    @classmethod
    def from_row(cls, row: Any) -> Portfolio:
        universe = json.loads(row["universe"]) if row["universe"] is not None else None
        return cls(
            id=row["id"],
            owner_id=row["owner_id"],
            name=row["name"],
            kind=row["kind"],
            broker_connection_id=row["broker_connection_id"],
            external_account_id=row["external_account_id"],
            base_currency=row["base_currency"],
            initial_cash=row["initial_cash"],
            allow_short=bool(row["allow_short"]),
            universe=tuple(universe) if universe is not None else None,
            risk_policy=json.loads(row["risk_policy_json"] or "{}"),
            construction=json.loads(row["construction_json"] or "{}"),
            status=row["status"],
            created_at=row["created_at"],
        )


@dataclass(frozen=True)
class Subscription:
    id: str
    user_id: str
    strategy_id: str
    portfolio_id: str | None
    mode: Mode
    weight: float
    risk_overrides: dict[str, Any]
    enabled: bool
    #: Filled from ``portfolio_runs`` by ``SubscriptionRepository`` reads
    #: (``stonks.accounts.paper``); a bare ``from_row`` reads the unused
    #: legacy column (always 0).
    paper_days_completed: int
    paper_last_as_of: str | None
    auto_enabled_at: str | None
    auto_enabled_by: str | None
    paused_reason: str | None
    created_at: str
    updated_at: str

    @property
    def auto_paused(self) -> bool:
        return self.mode.trades_live and self.paused_reason is not None

    @classmethod
    def from_row(cls, row: Any) -> Subscription:
        return cls(
            id=row["id"],
            user_id=row["user_id"],
            strategy_id=row["strategy_id"],
            portfolio_id=row["portfolio_id"],
            mode=Mode(row["mode"]),
            weight=float(row["weight"]),
            risk_overrides=json.loads(row["risk_overrides_json"] or "{}"),
            enabled=bool(row["enabled"]),
            paper_days_completed=int(row["paper_days_completed"]),
            paper_last_as_of=row["paper_last_as_of"],
            auto_enabled_at=row["auto_enabled_at"],
            auto_enabled_by=row["auto_enabled_by"],
            paused_reason=row["paused_reason"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


@dataclass(frozen=True)
class AuditEntry:
    id: int
    actor: str
    action: str
    target_kind: str
    target_id: str | None
    portfolio_id: str | None
    details: dict[str, Any]
    ip: str | None
    created_at: str
    #: How the actor came in (``session``, ``token``, ``cli``, ...), and the
    #: token id or the start of the session hash (REQ-API-AUTH-15).
    credential_kind: str | None = None
    credential_id: str | None = None

    @classmethod
    def from_row(cls, row: Any) -> AuditEntry:
        return cls(
            id=int(row["id"]),
            actor=row["actor"],
            action=row["action"],
            target_kind=row["target_kind"],
            target_id=row["target_id"],
            portfolio_id=row["portfolio_id"],
            details=json.loads(row["details_json"] or "{}"),
            ip=row["ip"],
            created_at=row["created_at"],
            credential_kind=row["credential_kind"],
            credential_id=row["credential_id"],
        )
