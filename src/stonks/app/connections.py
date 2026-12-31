"""ConnectionsAppService: the transport-facing view of
:class:`stonks.connections.service.ConnectionService`.

Thin on purpose: every call opens a state connection, runs the scoped
service call and turns its rows into response models. Domain errors become
app errors (404 for missing *or* not-yours ids, never 403). Credentials go
in through :meth:`connect_with_keys` and never come back out: no view here
has a field that could hold them.
"""

from __future__ import annotations

import concurrent.futures
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from stonks.accounts import AccountsError, NotFound, Role, Scope
from stonks.accounts.coins import QUOTE_CURRENCIES
from stonks.app.bulk import BulkFailure
from stonks.app.context import AppContext
from stonks.app.errors import (
    AppError,
    ConfigurationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from stonks.app.serialize import UtcDatetime
from stonks.app.upstream import call_upstream
from stonks.connections.base import (
    ConnectionInUse,
    ConnectionsError,
    KeyOutcome,
    ProviderAuthError,
    ProviderError,
    ProviderNotConfigured,
    mask_number,
)
from stonks.connections.exchange_state import ExchangeState
from stonks.connections.gateway_claims import (
    claim_gateway,
    claims,
    release_gateway,
    spare_gateways,
    usable_gateways,
)
from stonks.connections.models import (
    BrokerAccountRow,
    ConnectionRecord,
    ConnectionStatus,
    SyncResult,
    SyncStatus,
)
from stonks.connections.service import ConnectionService
from stonks.connections.settings import ConnectionsConfig
from stonks.connections.sync_state import SyncFreshness, SyncState
from stonks.connections.words import connection_words
from stonks.logging import get_logger
from stonks.security import SecretBox, SecretBoxError

_log = get_logger("stonks.app.connections")

#: Longest credential value accepted (API keys and secrets are far shorter).
CREDENTIAL_MAX = 1024

#: Connections synced side by side by :meth:`ConnectionsAppService.sync_all`.
_SYNC_ALL_WORKERS = 4


class ProviderUnavailableError(ConfigurationError):
    """The provider could not be reached or throttled us (503)."""

    title = "Provider unavailable"


# ---- request models --------------------------------------------------------------


class ConnectWithKeysRequest(BaseModel):
    """API-key connect. ``fields`` are the provider's ``credential_fields``
    (plus ``paper`` for brokers with a paper endpoint). They are write-only:
    never logged, stored only sealed, never returned."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    provider: str = Field(min_length=1, max_length=64)
    fields: dict[str, SecretStr] = Field(max_length=16)
    label: str | None = Field(default=None, max_length=120)
    #: For a crypto exchange: the only currency coins are bought and sold in
    #: (one of the provider's ``coin_currencies``). Omitted: EUR.
    coin_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


class StartPortalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = Field(min_length=1, max_length=64)
    #: Where the provider sends the browser back (``https``, or ``http`` on
    #: loopback). ``connection_id`` and a one-time ``state`` are appended.
    redirect_uri: str = Field(min_length=1, max_length=2048)
    #: Re-link an existing pending or broken connection of this provider.
    connection_id: str | None = Field(default=None, max_length=64)
    label: str | None = Field(default=None, max_length=120)


class LinkAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_account_id: str = Field(min_length=1, max_length=200)
    #: An existing broker-kind portfolio of yours; omitted: a new one.
    portfolio_id: str | None = Field(default=None, max_length=64)
    #: Name of the new portfolio (ignored with ``portfolio_id``).
    name: str | None = Field(default=None, max_length=120)


# ---- views ---------------------------------------------------------------------------


class ExchangeEntityView(BaseModel):
    """The company behind a crypto exchange, as checked against the EU
    register of crypto firms (REQ-LEAD-COIN-7)."""

    legal_entity: str
    #: The country whose authority licensed it (ISO code), and the authority.
    home_state: str
    authority: str
    #: The day this entry was compared with the register.
    checked_on: date
    #: The exchange's own page where keys are made and changed.
    keys_url: str
    #: The exchange documents no way to ask what a key may do, so the
    #: trader confirms in writing that withdrawal is off.
    confirm_withdrawal: bool
    #: What a connection may trade coins in, the default first.
    coin_currencies: list[str]
    #: A permission to give the key besides trading, in the exchange's own
    #: words, so deposits and withdrawals are read. Null: none.
    history_permission: str | None

    @classmethod
    def of(cls, provider: str) -> ExchangeEntityView | None:
        from stonks.execution.brokers.crypto.profiles.registry import exchange_profiles

        profile = exchange_profiles().get(provider)
        if profile is None:
            return None
        return cls(
            legal_entity=profile.entity.legal_name,
            home_state=profile.entity.home_state,
            authority=profile.entity.authority,
            checked_on=profile.entity.checked_on,
            keys_url=profile.keys_url,
            confirm_withdrawal=not profile.reports_permissions,
            coin_currencies=list(QUOTE_CURRENCIES),
            history_permission=profile.movements_permission,
        )


class ProviderView(BaseModel):
    name: str
    display_name: str
    auth_flow: str
    capabilities: list[str]
    #: What ``POST /api/connections/keys`` expects in ``fields``.
    credential_fields: list[str]
    can_trade: bool
    #: An admin turned it on and it is configured: only these can be connected.
    enabled: bool
    #: The provider offers paper (simulated money) accounts.
    has_paper: bool
    #: Trading needs a gateway an admin runs on the server (IBKR). eToro
    #: and the other API providers need none.
    needs_gateway: bool
    #: For a gateway provider, the gateways you may use: the ones an admin
    #: set up for everyone and your own (``GET /api/connections/gateways``).
    gateways: list[str] = Field(default_factory=list)
    #: For a crypto exchange, the company behind it. Null for a broker.
    exchange: ExchangeEntityView | None = None
    #: Why a provider that could trade only reads in this version: its
    #: adapter has not passed the broker checks (REQ-LEAD-BRK-5).
    read_only_reason: str | None = None


def visible_providers(
    views: list[ProviderView], *, admin: bool, gateways: list[str]
) -> list[ProviderView]:
    """The providers a person can act on: test providers only when turned
    on, turned-off ones only for an admin (who can turn them on), and each
    gateway provider with the configured gateways to pick from."""
    shown: list[ProviderView] = []
    for v in views:
        if v.name.startswith("fake") and not v.enabled:
            continue
        if not v.enabled and not admin:
            continue
        if v.needs_gateway:
            v = v.model_copy(update={"gateways": sorted(gateways)})
        shown.append(v)
    return shown


class ConfirmWithdrawalOffRequest(BaseModel):
    """The trader's written word that withdrawal is off for the key."""

    model_config = ConfigDict(extra="forbid")

    #: Exactly ``WITHDRAWAL IS OFF``.
    statement: str = Field(min_length=1, max_length=64)


class ExchangeStateView(BaseModel):
    """What the checks of a crypto exchange connection last found
    (REQ-LEAD-COIN-7 to -9)."""

    legal_entity: str
    home_state: str
    keys_url: str
    #: ``ok``, ``withdraw`` (it can move money out), ``unanswered`` or
    #: ``undocumented`` (the exchange cannot be asked).
    key_outcome: KeyOutcome | None
    key_checked_at: UtcDatetime | None
    #: Permissions to take off the key, in the exchange's own words.
    remove: list[str]
    needs_confirmation: bool
    #: The permission to add to the key, in the exchange's own words, so
    #: Stonks finds deposits, withdrawals and coins bought elsewhere. Null
    #: when nothing is missing.
    history_permission: str | None
    confirmed_at: UtcDatetime | None
    #: ``listed``, ``left`` or ``unread``. Null before the first reading.
    register_outcome: Literal["listed", "left", "unread"] | None
    register_checked_at: UtcDatetime | None
    register_date: date | None
    #: ``buys``: no new buys, sells still go out. ``all``: no new order.
    stopped: Literal["none", "buys", "all"]
    reasons: list[str]


class ConnectionView(BaseModel):
    id: str
    provider: str
    label: str | None
    status: ConnectionStatus
    last_sync_at: UtcDatetime | None
    last_sync_status: SyncStatus | None
    last_error: str | None
    consecutive_failures: int
    next_sync_at: UtcDatetime | None
    created_at: UtcDatetime
    updated_at: UtcDatetime
    #: How fresh its figures are: ``stale`` after two missed intervals.
    #: ``last_error`` says why for ``error``, ``next_sync_at`` the next try.
    sync_state: SyncState
    #: Broker accounts this connection has seen.
    accounts_count: int = 0
    #: For a crypto exchange, what its key and register checks found.
    exchange: ExchangeStateView | None = None

    @classmethod
    def of(
        cls,
        r: ConnectionRecord,
        accounts_count: int = 0,
        exchange: ExchangeState | None = None,
        *,
        freshness: SyncFreshness,
    ) -> ConnectionView:
        return cls(
            sync_state=freshness.state,
            accounts_count=accounts_count,
            exchange=ExchangeStateView(**asdict(exchange)) if exchange is not None else None,
            id=r.id,
            provider=r.provider,
            label=r.label,
            status=r.status,
            last_sync_at=r.last_sync_at,  # type: ignore[arg-type]
            last_sync_status=r.last_sync_status,
            last_error=r.last_error,
            consecutive_failures=r.consecutive_failures,
            next_sync_at=r.next_sync_at,  # type: ignore[arg-type]
            created_at=r.created_at,  # type: ignore[arg-type]
            updated_at=r.updated_at,  # type: ignore[arg-type]
        )


class IbkrGatewayChoice(BaseModel):
    """An IB Gateway for a person's own IBKR login (REQ-EXEC-CONN-10)."""

    name: str
    mode: Literal["paper", "live"]
    #: Yours already, else free to take.
    yours: bool
    #: The last characters of the account you named.
    account_mask: str | None = None
    claimed_at: UtcDatetime | None = None


class ClaimGatewayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gateway: str = Field(min_length=1, max_length=64)
    #: Your IBKR account number. Every connect checks the gateway is logged
    #: in to it. Never a username or a password.
    account_id: str = Field(min_length=1, max_length=16)


class BrokerAccountView(BaseModel):
    connection_id: str
    external_account_id: str
    name: str
    institution: str | None
    number_mask: str | None
    currency: str
    #: The portfolio mirroring this account, if linked.
    portfolio_id: str | None

    @classmethod
    def of(cls, r: BrokerAccountRow) -> BrokerAccountView:
        return cls(**{f: getattr(r, f) for f in cls.model_fields})


class PortalLinkView(BaseModel):
    connection_id: str
    #: One-time provider URL to open in the browser.
    url: str
    expires_at: UtcDatetime


class LinkResultView(BaseModel):
    connection_id: str
    external_account_id: str
    portfolio_id: str


class PortfolioSyncView(BaseModel):
    portfolio_id: str
    external_account_id: str
    snapshot_id: int | None
    positions: int
    #: Raw symbols no ticker maps to ("not covered").
    unmapped: list[str]
    activities_new: int
    activities_seen: int
    error: str | None


class SyncResultView(BaseModel):
    connection_id: str
    status: SyncStatus
    portfolios: list[PortfolioSyncView]
    error: str | None
    next_sync_at: UtcDatetime | None
    accounts_seen: int


class SyncAllView(BaseModel):
    """Every connection of the caller synced at once (REQ-API-ERR-10):
    ``ok`` holds each sync that worked (``status`` ``ok`` or ``partial``),
    ``failed`` each connection that could not sync, with the reason."""

    ok: list[SyncResultView]
    failed: list[BulkFailure]


class DisconnectView(BaseModel):
    connection_id: str
    #: Portfolios that mirrored this connection; unlinked and archived.
    archived_portfolios: list[str]
    #: Whether the provider-side user was removed (None: the provider has none).
    remote_removed: bool | None
    remote_error: str | None


# ---- service ------------------------------------------------------------------------


def _config_from(context: AppContext) -> ConnectionsConfig:
    existing = getattr(context.settings, "connections", None)
    if isinstance(existing, ConnectionsConfig):
        return existing
    return ConnectionsConfig.load()


@contextmanager
def translate_errors() -> Iterator[None]:
    """Domain errors -> app errors. Messages from the connections layer are
    already credential-free (see ``connections.service``). A provider's
    answer becomes one plain sentence (``connections.words``), and its own
    text goes to the log."""
    try:
        yield
    except NotFound as exc:
        raise NotFoundError(str(exc)) from None
    except ProviderNotConfigured as exc:
        raise ConfigurationError(str(exc)) from None
    except ProviderAuthError as exc:
        _log.warning("connections.login_refused", error=str(exc))
        raise ValidationError(connection_words(exc)) from None
    except ProviderError as exc:
        _log.warning("connections.provider_error", error=str(exc))
        raise ProviderUnavailableError(connection_words(exc)) from None
    except ConnectionInUse as exc:
        raise ConflictError(str(exc)) from None
    except (ConnectionsError, AccountsError) as exc:
        raise ValidationError(str(exc)) from None
    except SecretBoxError as exc:
        # Key names only (never key material), but keep the text generic.
        _log.error("connections.secret_box_error", error_type=type(exc).__name__)
        raise ConfigurationError(
            "credential encryption is not configured on the server (STONKS_SECRET_KEYS)"
        ) from None


class ConnectionsAppService:
    def __init__(
        self,
        context: AppContext,
        *,
        config: ConnectionsConfig | None = None,
        box: SecretBox | None = None,
        transports: Mapping[str, Any] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """``config`` defaults to ``settings.connections`` (once that field
        exists), else ``[connections]`` of the TOML file plus the
        environment. ``box`` and ``transports`` are for tests."""
        self._ctx = context
        self._config = config
        self._box = box
        self._transports = dict(transports or {})
        self._clock = clock

    @property
    def config(self) -> ConnectionsConfig:
        if self._config is None:
            self._config = _config_from(self._ctx)
        return self._config

    @contextmanager
    def _service(self) -> Iterator[ConnectionService]:
        with self._ctx.state() as state, translate_errors():
            kwargs: dict[str, Any] = {"box": self._box, "transports": self._transports}
            if self._clock is not None:
                kwargs["clock"] = self._clock
            yield ConnectionService(state, self.config, **kwargs)

    # ---- reads ---------------------------------------------------------------

    def providers(self, scope: Scope) -> list[ProviderView]:
        with self._service() as svc:
            views = [
                ProviderView(
                    name=p.name,
                    display_name=p.display_name,
                    auth_flow=p.auth_flow,
                    capabilities=list(p.capabilities),
                    credential_fields=list(p.credential_fields),
                    can_trade=p.can_trade,
                    enabled=p.enabled,
                    has_paper=p.has_paper,
                    needs_gateway=p.needs_gateway,
                    exchange=ExchangeEntityView.of(p.name),
                    read_only_reason=p.read_only_reason,
                )
                for p in svc.providers(scope)
            ]
        gateways = usable_gateways(self._ctx.settings.brokers.ibkr, scope.user_id)
        return visible_providers(views, admin=scope.role == Role.ADMIN, gateways=gateways)

    def list(self, scope: Scope) -> list[ConnectionView]:
        with self._service() as svc:
            records = svc.list(scope)
            counts = svc.account_counts([r.id for r in records])
            return [
                ConnectionView.of(
                    r, counts[r.id], svc.exchange_state(r), freshness=svc.freshness(r)
                )
                for r in records
            ]

    def get(self, scope: Scope, connection_id: str) -> ConnectionView:
        with self._service() as svc:
            return _view(svc, svc.get(scope, connection_id))

    def accounts(self, scope: Scope, connection_id: str) -> list[BrokerAccountView]:
        with self._service() as svc:
            return [BrokerAccountView.of(a) for a in svc.accounts(scope, connection_id)]

    # ---- a gateway for your own IBKR login (REQ-EXEC-CONN-10) ------------------

    def gateways(self, scope: Scope) -> list[IbkrGatewayChoice]:
        """Your own gateways, then the ones free to take."""
        config = self._ctx.settings.brokers.ibkr
        with self._ctx.state() as state:
            mine = [
                IbkrGatewayChoice(
                    name=c.gateway,
                    mode=config.gateways[c.gateway].mode,
                    yours=True,
                    account_mask=mask_number(c.account_id),
                    claimed_at=c.claimed_at,  # type: ignore[arg-type]
                )
                for c in claims(state).values()
                if c.user_id == scope.user_id
                and c.released_at is None
                and c.gateway in config.gateways
            ]
            free = [
                IbkrGatewayChoice(name=name, mode=gw.mode, yours=False)
                for name, gw in spare_gateways(config, state).items()
            ]
        return [*sorted(mine, key=lambda g: g.name), *sorted(free, key=lambda g: g.name)]

    def claim_gateway(self, scope: Scope, request: ClaimGatewayRequest) -> IbkrGatewayChoice:
        self._require_real_money(scope)
        with self._ctx.state() as state, translate_errors():
            claim = claim_gateway(
                state,
                scope,
                self._ctx.settings.brokers.ibkr,
                request.gateway,
                request.account_id,
            )
        self._ctx.invalidate_settings()
        return next(g for g in self.gateways(scope) if g.name == claim.gateway)

    def release_gateway(self, scope: Scope, name: str) -> None:
        with self._ctx.state() as state, translate_errors():
            if not release_gateway(state, scope, name):
                raise NotFoundError(f"you have no gateway named {name!r}")
        self._ctx.invalidate_settings()

    # ---- writes (audited by ConnectionService) --------------------------------

    def _require_real_money(self, scope: Scope, *, continuing: bool = False) -> None:
        """REQ-ACCT-REG-5, REQ-ACCT-REG-20: a broker connection reaches real
        money, so it waits for the account checks. Signing in to a connected
        broker again is ``continuing``."""
        from stonks.accounts.real_money import require_real_money

        with self._ctx.state() as state:
            require_real_money(
                state,
                scope.user_id,
                self._ctx.settings.accounts.signup.versions,
                continuing=continuing,
            )

    def connect_with_keys(self, scope: Scope, request: ConnectWithKeysRequest) -> ConnectionView:
        self._require_real_money(scope)
        fields = {k: v.get_secret_value() for k, v in request.fields.items()}
        if any(len(v) > CREDENTIAL_MAX for v in fields.values()):
            raise ValidationError(f"credential values must be at most {CREDENTIAL_MAX} characters")

        def connect() -> ConnectionView:
            with self._service() as svc:
                record = svc.connect_with_keys(
                    scope,
                    request.provider,
                    fields,
                    label=request.label,
                    coin_currency=request.coin_currency,
                )
                return _view(svc, record)

        return self._upstream(request.provider, connect)

    def _upstream[T](self, provider: str, fn: Callable[[], T]) -> T:
        """``fn`` with the request deadline for broker calls (REQ-API-ERR-12):
        503 ``upstream_unavailable`` naming ``provider`` after 10 s."""
        return call_upstream(provider, fn, timeout=self._ctx.settings.api.upstream_timeout_seconds)

    def start_portal(self, scope: Scope, request: StartPortalRequest) -> PortalLinkView:
        self._require_real_money(scope, continuing=request.connection_id is not None)
        with self._service() as svc:
            link = svc.start_portal(
                scope,
                request.provider,
                request.redirect_uri,
                connection_id=request.connection_id,
                label=request.label,
            )
        return PortalLinkView(
            connection_id=link.connection_id,
            url=link.url,
            expires_at=link.expires_at,  # type: ignore[arg-type]
        )

    def complete_portal(
        self, scope: Scope, connection_id: str, state: str, outcome: str | None = None
    ) -> ConnectionView:
        with self._service() as svc:
            record = svc.complete_portal(scope, connection_id, state, outcome=outcome)
            return _view(svc, record)

    def link_account(
        self, scope: Scope, connection_id: str, request: LinkAccountRequest
    ) -> LinkResultView:
        with self._service() as svc:
            portfolio_id = svc.link_account(
                scope,
                connection_id,
                request.external_account_id,
                portfolio_id=request.portfolio_id,
                name=request.name,
            )
        return LinkResultView(
            connection_id=connection_id,
            external_account_id=request.external_account_id,
            portfolio_id=portfolio_id,
        )

    def sync(self, scope: Scope, connection_id: str) -> SyncResultView:
        provider = self.get(scope, connection_id).provider  # 404 before any call

        def run() -> SyncResult:
            with self._service() as svc:
                return svc.sync(scope, connection_id)

        r = self._upstream(provider, run)
        return SyncResultView(
            connection_id=r.connection_id,
            status=r.status,
            portfolios=[
                PortfolioSyncView(
                    portfolio_id=p.portfolio_id,
                    external_account_id=p.external_account_id,
                    snapshot_id=p.snapshot_id,
                    positions=p.positions,
                    unmapped=list(p.unmapped),
                    activities_new=p.activities_new,
                    activities_seen=p.activities_seen,
                    error=p.error,
                )
                for p in r.portfolios
            ],
            error=r.error,
            next_sync_at=r.next_sync_at,  # type: ignore[arg-type]
            accounts_seen=r.accounts_seen,
        )

    def check_key(self, scope: Scope, connection_id: str) -> ConnectionView:
        """Ask the exchange again what the key may do (REQ-LEAD-COIN-9)."""
        provider = self.get(scope, connection_id).provider  # 404 before any call

        def run() -> ConnectionView:
            with self._service() as svc:
                svc.check_exchange(scope, connection_id)
                return _view(svc, svc.get(scope, connection_id))

        return self._upstream(provider, run)

    def confirm_withdrawal_off(
        self, scope: Scope, connection_id: str, request: ConfirmWithdrawalOffRequest
    ) -> ConnectionView:
        """The trader's written word for an exchange that cannot be asked."""
        with self._service() as svc:
            svc.confirm_withdrawal_off(scope, connection_id, request.statement)
            return _view(svc, svc.get(scope, connection_id))

    def sync_all(self, scope: Scope) -> SyncAllView:
        """Sync every connection of the caller, up to four side by side, so
        the request lasts about one provider deadline for a usual person
        (REQ-API-ERR-12). One connection failing never stops the others
        (REQ-API-ERR-10)."""
        ids = [c.id for c in self.list(scope)]
        if not ids:
            return SyncAllView(ok=[], failed=[])
        workers = min(len(ids), _SYNC_ALL_WORKERS)
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="sync-all"
        ) as pool:
            futures = [pool.submit(self.sync, scope, cid) for cid in ids]
        ok: list[SyncResultView] = []
        failed: list[BulkFailure] = []
        for cid, future in zip(ids, futures, strict=True):
            try:
                result = future.result()
            except AppError as exc:
                failed.append(BulkFailure(id=cid, reason=str(exc)))
                continue
            except Exception as exc:  # the others already synced: say so, never 500
                _log.error(
                    "connections.sync_all_failed", connection_id=cid, error_type=type(exc).__name__
                )
                failed.append(
                    BulkFailure(id=cid, reason="Stonks could not sync it, try again in a minute")
                )
                continue
            if result.status == "error":
                failed.append(BulkFailure(id=cid, reason=result.error or "the sync failed"))
            else:
                ok.append(result)
        return SyncAllView(ok=ok, failed=failed)

    def disconnect(self, scope: Scope, connection_id: str) -> DisconnectView:
        with self._service() as svc:
            r = svc.disconnect(scope, connection_id)
        return DisconnectView(
            connection_id=r.connection_id,
            archived_portfolios=list(r.archived_portfolios),
            remote_removed=r.remote_removed,
            remote_error=r.remote_error,
        )


def _view(svc: Any, record: ConnectionRecord) -> ConnectionView:
    count = svc.account_counts([record.id])[record.id]
    return ConnectionView.of(
        record, count, svc.exchange_state(record), freshness=svc.freshness(record)
    )
