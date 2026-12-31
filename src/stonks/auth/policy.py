"""Who may do what, in one place.

Each :class:`Permission` maps to a :class:`Rule`: the roles that may hold
it, the credential scopes that grant it, and whether it needs a fresh
second factor (step-up) or a browser session. Services call
:func:`require`; routers never check roles themselves.

Step-up actions are refused for API tokens (403 ``step_up_required``):
they are done in the UI, where the user can prove the second factor.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from stonks.accounts import Role
from stonks.auth.errors import ConsentRequired, PermissionDenied, StepUpRequired
from stonks.auth.principal import ApiScope, Principal

_ALL = frozenset(Role)
_TRADERS = frozenset({Role.TRADER, Role.ADMIN})
_ADMINS = frozenset({Role.ADMIN})
#: Everyone but the deputy, who only stops trading (REQ-OPS-ABS-2).
_USERS = frozenset({Role.VIEWER, Role.TRADER, Role.ADMIN})


class Permission(StrEnum):
    #: A route anyone may call without signing in: sign-up and its email
    #: steps, and the password reset by email (REQ-API-AUTH-21). Declaring it
    #: is the only way a write stays open, so the choice shows in the code,
    #: in ``x-permission`` and in the route-table test.
    PUBLIC = "public"
    #: A step of signing in: it proves its own credential (the password, or
    #: the session cookie that waits for a second factor), so no permission
    #: could be checked yet.
    SIGN_IN = "auth.sign_in"
    READ = "data.read"
    PORTFOLIO_MANAGE = "portfolio.manage"
    PORTFOLIO_TRADE = "portfolio.trade"
    AUTO_ENABLE = "subscription.auto_enable"
    #: Put more at stake on a real-money plan: raise its amount, change its
    #: mix or move it to Automatic (REQ-LEAD-PLAN-8). Pausing, lowering or
    #: ending a plan never needs it (P40: reducing risk is always free).
    PLAN_RAISE = "plan.raise"
    CONNECTION_MANAGE = "connection.manage"
    LAB_RUN = "lab.run"
    KILLSWITCH_USER = "killswitch.user"
    #: Press Stop trading: a trader for their own books, an admin or the
    #: deputy for every book. Only ever lowers risk: resuming, clearing and
    #: single strategies are other permissions (REQ-OPS-ABS-2).
    TRADING_STOP = "trading.stop"
    #: Stop every portfolio at once.
    TRADING_STOP_ALL = "trading.stop_all"
    #: Resume a kill switch that covers a real-money book (REQ-PORT-HALT-10).
    #: A paper-only resume needs only ``KILLSWITCH_USER``.
    KILLSWITCH_RESUME = "killswitch.resume"
    RISK_RESET = "risk.reset"
    #: Clear a halt on a real-money book (REQ-PORT-HALT-19, REQ-EXEC-HALT-5).
    RISK_RESET_LIVE = "risk.reset_live"
    NOTIFICATIONS_MANAGE = "notifications.manage"
    #: Your own push devices, Telegram link and quiet hours. They touch only
    #: you, so every role may (owner decision NOTIF1, REQ-NOTIF-ROLE-2).
    #: Preferences, webhook and alert rules stay ``notifications.manage``.
    NOTIFICATIONS_SELF = "notifications.self"
    #: Resume a stop that covers every portfolio.
    KILLSWITCH_GLOBAL = "killswitch.global"
    #: Govern a strategy you made: demote, retire, review it or reject one of
    #: its model versions. These can change other people's trading, so the
    #: service also asks that the caller is its author or an admin
    #: (``app/strategy_access.py``, Owner S10).
    STRATEGY_PROMOTE = "strategy.promote"
    #: Approve a strategy (promote to ``active``), or swap in a model version
    #: of one you made. Any trader may approve (Owner S10): it starts nobody
    #: else's trading. It opens the way to real money, so it needs a fresh
    #: second factor on the server (REQ-STRAT-SEC-3).
    STRATEGY_GO_LIVE = "strategy.go_live"
    #: Put a Studio draft, a lab result or the starter set On trial. On trial
    #: is paper only and changes nothing for anyone else.
    STRATEGY_TRIAL = "strategy.trial"
    CODE_STRATEGIES = "strategy.code"
    #: Do the one final check of a strategy you made, on the months its tests
    #: keep back (owner FLOW18). It happens once, so only the person in a
    #: signed-in browser may, never a token or the assistant (FLOW16).
    LOCKBOX_OPEN = "strategy.lockbox"
    #: Accept a change the assistant suggested to a strategy, or take a copy
    #: another member sent. A person looks at it first, so only they may, in
    #: a signed-in browser (REQ-FLOW-AI-1, REQ-FLOW-SHARE-2).
    FLOW_ACCEPT = "strategy.accept_change"
    #: Delete a universe, or change the one the tick trades: both reach every
    #: person's portfolio, so admins only.
    UNIVERSE_ADMIN = "universe.admin"
    OPERATIONS_RUN = "operations.run"
    BACKUP_RESTORE = "backups.restore"
    RISK_GLOBAL = "risk.global"
    PORTFOLIO_TOTALS = "portfolio.totals"
    USERS_READ = "users.read"
    USERS_MANAGE = "users.manage"
    #: Help a person from the people portal without changing their account:
    #: send the confirmation email again or a test notification.
    USERS_SUPPORT = "users.support"
    #: Browse and export the audit log of every person (REQ-UX-AUDIT-2).
    AUDIT_READ = "audit.read"
    TOKENS_MANAGE = "tokens.manage"
    TOKENS_REVOKE = "tokens.revoke"
    RECOVERY_CODES = "mfa.recovery_codes"
    PASSWORD_CHANGE = "password.change"
    #: A manual order on a book that trades real money (roadmap 20.1).
    ORDER_LIVE = "orders.live"
    #: Approve an order draft, so it is placed (roadmap 20.4). Browser only.
    ORDER_APPROVE = "orders.approve"
    #: Let one blocked manual order through once (REQ-PORT-PRE-11): the
    #: portfolio's own trader, in a signed-in browser with a fresh second
    #: factor.
    RISK_OVERRIDE = "risk.override"
    #: A live portfolio's allocation and account profile (roadmap 19.6, 19.7).
    LIVE_MANAGE = "live.manage"
    #: Publish a sealed record of your own portfolio as public files
    #: (REQ-LEAD-PUB-1): its owner only, in a signed-in browser with a fresh
    #: second factor. The service also asks that the portfolio is theirs.
    RECORD_PUBLISH = "records.publish"
    #: A remote lab worker claims, runs and reports lab jobs (roadmap 14.9).
    LAB_WORKER = "lab.worker"
    #: Read every component's coarse health (``GET /api/status/components``),
    #: for the status page outside the app.
    STATUS_READ = "status.read"
    #: Read the system settings an admin may edit in the console (F61).
    SETTINGS_READ = "settings.read"
    #: Change or reset one of them. Risk limits guard real money, so it
    #: needs a fresh second factor like a restore.
    SETTINGS_MANAGE = "settings.manage"
    #: Open and rename simulated portfolios, and follow strategies in notify
    #: or paper mode on them. No money moves, so every role may (open
    #: sign-up: a new viewer paper trades). The services still need
    #: ``portfolio.trade`` for approve and auto and for broker portfolios.
    PAPER_MANAGE = "paper.manage"
    #: Your own account: read and accept the terms and notices.
    ACCOUNT_SELF = "account.self"
    #: End what opens your own account: browser sessions, API tokens, the
    #: Telegram link. A fresh second factor, so a stolen session cannot
    #: lock the person out (REQ-ACCT-SESS-8).
    ACCESS_END = "access.end"
    #: Export your own data (a fresh second factor to start one).
    ACCOUNT_EXPORT = "account.export"
    #: Delete your own account (typed phrase plus a fresh second factor).
    ACCOUNT_DELETE = "account.delete"
    #: The deployer's machine token (REQ-OPS-CD, docs/design/auto-deploy.md
    #: section 8): the readiness answer, deploy notices, audit records and
    #: the admin roster. Only an API token with that scope, never a person.
    DEPLOY_AGENT = "deploy.agent"
    #: Read the Deploys view and pause, resume or start a deploy (admins).
    DEPLOY_MANAGE = "deploy.manage"
    #: Roll back to the previous release. It restarts the app, so it needs a
    #: fresh second factor like a restore.
    DEPLOY_ROLLBACK = "deploy.rollback"
    #: Prepare the app for a restart (the drain) and let it exit by
    #: itself: admins and the deployer's machine token.
    APP_RESTART = "app.restart"
    #: Read the platform monitor's detail in the console's Platform tab:
    #: host, GPU, containers and redacted log tails (containers plan
    #: section 5). Admins in a signed-in browser only, never an API token.
    PLATFORM_READ = "platform.read"


@dataclass(frozen=True)
class Rule:
    roles: frozenset[Role]
    scopes: frozenset[ApiScope]  # any one of them grants it
    step_up: bool = False
    session_only: bool = False
    #: For machines: an API token with the scope, never a browser session or
    #: the shared API token, whatever their role may do.
    token_only: bool = False
    #: Never the assistant, whatever its person may do.
    by_person: bool = False


#: Permissions a route declares without needing a principal.
NO_PRINCIPAL: frozenset[Permission] = frozenset({Permission.PUBLIC, Permission.SIGN_IN})


POLICY: dict[Permission, Rule] = {
    Permission.PUBLIC: Rule(_ALL, frozenset(ApiScope)),
    Permission.SIGN_IN: Rule(_ALL, frozenset(ApiScope)),
    Permission.READ: Rule(_ALL, frozenset({ApiScope.READ})),
    Permission.PORTFOLIO_MANAGE: Rule(_TRADERS, frozenset({ApiScope.TRADE})),
    Permission.PORTFOLIO_TRADE: Rule(_TRADERS, frozenset({ApiScope.TRADE})),
    Permission.AUTO_ENABLE: Rule(_TRADERS, frozenset({ApiScope.TRADE}), step_up=True),
    Permission.PLAN_RAISE: Rule(_TRADERS, frozenset({ApiScope.TRADE}), step_up=True),
    Permission.CONNECTION_MANAGE: Rule(_TRADERS, frozenset({ApiScope.TRADE}), step_up=True),
    Permission.LAB_RUN: Rule(_TRADERS, frozenset({ApiScope.LAB})),
    Permission.TRADING_STOP: Rule(
        _TRADERS | {Role.DEPUTY}, frozenset({ApiScope.TRADE, ApiScope.STOP})
    ),
    Permission.TRADING_STOP_ALL: Rule(
        _ADMINS | {Role.DEPUTY}, frozenset({ApiScope.ADMIN, ApiScope.STOP})
    ),
    Permission.KILLSWITCH_USER: Rule(_TRADERS, frozenset({ApiScope.TRADE})),
    Permission.KILLSWITCH_RESUME: Rule(_TRADERS, frozenset({ApiScope.TRADE}), step_up=True),
    Permission.RISK_RESET: Rule(_TRADERS, frozenset({ApiScope.TRADE})),
    # Clearing a halt on real money reopens buys with real money.
    Permission.RISK_RESET_LIVE: Rule(_TRADERS, frozenset({ApiScope.TRADE}), step_up=True),
    Permission.NOTIFICATIONS_MANAGE: Rule(_TRADERS, frozenset({ApiScope.TRADE})),
    Permission.NOTIFICATIONS_SELF: Rule(
        _USERS, frozenset({ApiScope.READ, ApiScope.PAPER, ApiScope.TRADE})
    ),
    Permission.KILLSWITCH_GLOBAL: Rule(_ADMINS, frozenset({ApiScope.ADMIN})),
    Permission.STRATEGY_PROMOTE: Rule(_TRADERS, frozenset({ApiScope.TRADE, ApiScope.ADMIN})),
    Permission.STRATEGY_GO_LIVE: Rule(
        _TRADERS, frozenset({ApiScope.TRADE, ApiScope.ADMIN}), step_up=True
    ),
    # The assistant never puts a strategy on trial (REQ-FLOW-AI-5).
    Permission.STRATEGY_TRIAL: Rule(
        _TRADERS, frozenset({ApiScope.LAB, ApiScope.ADMIN}), by_person=True
    ),
    # Code strategies run in the sandbox (REQ-STRAT-CODE-2, -7), so any
    # trader may write one once the server turns them on.
    Permission.CODE_STRATEGIES: Rule(_TRADERS, frozenset({ApiScope.LAB, ApiScope.ADMIN})),
    Permission.LOCKBOX_OPEN: Rule(_TRADERS, frozenset({ApiScope.LAB}), session_only=True),
    Permission.FLOW_ACCEPT: Rule(_TRADERS, frozenset({ApiScope.LAB}), session_only=True),
    Permission.UNIVERSE_ADMIN: Rule(_ADMINS, frozenset({ApiScope.ADMIN})),
    Permission.OPERATIONS_RUN: Rule(_ADMINS, frozenset({ApiScope.ADMIN})),
    Permission.BACKUP_RESTORE: Rule(_ADMINS, frozenset({ApiScope.ADMIN}), step_up=True),
    Permission.RISK_GLOBAL: Rule(_ADMINS, frozenset({ApiScope.ADMIN})),
    # Sums across every trader, never anyone's holdings.
    Permission.PORTFOLIO_TOTALS: Rule(_ADMINS, frozenset({ApiScope.ADMIN})),
    Permission.USERS_READ: Rule(_ADMINS, frozenset({ApiScope.ADMIN})),
    Permission.USERS_MANAGE: Rule(_ADMINS, frozenset({ApiScope.ADMIN}), step_up=True),
    Permission.USERS_SUPPORT: Rule(_ADMINS, frozenset({ApiScope.ADMIN})),
    Permission.AUDIT_READ: Rule(_ADMINS, frozenset({ApiScope.ADMIN})),
    Permission.TOKENS_MANAGE: Rule(_USERS, frozenset({ApiScope.READ}), session_only=True),
    # Any credential of the owner may revoke (a leaked token can revoke itself).
    Permission.TOKENS_REVOKE: Rule(_USERS, frozenset(ApiScope)),
    Permission.RECOVERY_CODES: Rule(_ALL, frozenset({ApiScope.READ}), step_up=True),
    Permission.PASSWORD_CHANGE: Rule(_ALL, frozenset({ApiScope.READ}), step_up=True),
    # Real money needs a fresh second factor, so never an API token.
    Permission.ORDER_LIVE: Rule(_TRADERS, frozenset({ApiScope.TRADE}), step_up=True),
    # Drafts come from the assistant; only the person, signed in with a
    # fresh second factor, turns one into an order.
    Permission.ORDER_APPROVE: Rule(_TRADERS, frozenset({ApiScope.TRADE}), step_up=True),
    Permission.LIVE_MANAGE: Rule(_TRADERS, frozenset({ApiScope.TRADE}), step_up=True),
    # Making a record public cannot be undone for copies: never an API token.
    Permission.RECORD_PUBLISH: Rule(
        _TRADERS, frozenset({ApiScope.TRADE}), step_up=True, session_only=True
    ),
    # A one-time waiver of a pre-trade limit: never an API token.
    Permission.RISK_OVERRIDE: Rule(
        _TRADERS, frozenset({ApiScope.TRADE}), step_up=True, session_only=True
    ),
    # Its own scope: the worker writes results for every owner and registers
    # strategies, so only an admin mints one, and it can do nothing else.
    Permission.LAB_WORKER: Rule(_ADMINS, frozenset({ApiScope.LAB_WORKER})),
    # Its own confined scope, so the status page's token reads this and
    # nothing else. Admins may read it too.
    Permission.STATUS_READ: Rule(_ADMINS, frozenset({ApiScope.STATUS_PROBE, ApiScope.ADMIN})),
    Permission.SETTINGS_READ: Rule(_ADMINS, frozenset({ApiScope.ADMIN})),
    Permission.SETTINGS_MANAGE: Rule(_ADMINS, frozenset({ApiScope.ADMIN}), step_up=True),
    Permission.PAPER_MANAGE: Rule(_USERS, frozenset({ApiScope.PAPER, ApiScope.TRADE})),
    Permission.ACCOUNT_SELF: Rule(_ALL, frozenset({ApiScope.READ}), session_only=True),
    Permission.ACCESS_END: Rule(_ALL, frozenset({ApiScope.READ}), step_up=True, session_only=True),
    Permission.ACCOUNT_EXPORT: Rule(_ALL, frozenset({ApiScope.READ}), session_only=True),
    Permission.ACCOUNT_DELETE: Rule(
        _ALL, frozenset({ApiScope.READ}), step_up=True, session_only=True
    ),
    # Its own confined scope, like the lab worker: only an admin mints one.
    Permission.DEPLOY_AGENT: Rule(_ADMINS, frozenset({ApiScope.DEPLOY_AGENT}), token_only=True),
    Permission.DEPLOY_MANAGE: Rule(_ADMINS, frozenset({ApiScope.ADMIN})),
    Permission.DEPLOY_ROLLBACK: Rule(_ADMINS, frozenset({ApiScope.ADMIN}), step_up=True),
    Permission.APP_RESTART: Rule(_ADMINS, frozenset({ApiScope.ADMIN, ApiScope.DEPLOY_AGENT})),
    Permission.PLATFORM_READ: Rule(_ADMINS, frozenset({ApiScope.ADMIN}), session_only=True),
}


def allowed(principal: Principal, permission: Permission) -> bool:
    try:
        require(principal, permission)
    except PermissionDenied:
        return False
    return True


def require_consent(principal: Principal) -> None:
    """Raise :class:`ConsentRequired` while ``principal`` has not accepted
    the current terms, privacy notice or risk notice."""
    if principal.consent_due:
        raise ConsentRequired(list(principal.consent_due))


def role_may(role: Role, permission: Permission) -> bool:
    """Whether ``role`` can ever hold ``permission``, whatever credential it
    signed in with. For guidance only: services still call :func:`require`."""
    return role in POLICY[permission].roles


def require(principal: Principal, permission: Permission) -> None:
    """Raise :class:`PermissionDenied` (or :class:`StepUpRequired`) unless
    ``principal`` holds ``permission``."""
    rule = POLICY[permission]
    if principal.role not in rule.roles or not (principal.scopes & rule.scopes):
        raise PermissionDenied(f"{permission.value} is not allowed for this principal")
    if rule.session_only and principal.via != "session":
        raise PermissionDenied(f"{permission.value} needs a signed-in browser session")
    if rule.by_person and principal.via == "assistant":
        raise PermissionDenied(f"{permission.value} is for the person, never for the assistant")
    if rule.token_only and principal.via != "token":
        raise PermissionDenied(f"{permission.value} needs its own API token")
    if rule.step_up and not (principal.via == "session" and principal.mfa_fresh):
        raise StepUpRequired(
            f"{permission.value} needs a fresh second factor; confirm it in the web app"
        )
