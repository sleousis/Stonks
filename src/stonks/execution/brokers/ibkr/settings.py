"""``[brokers.ibkr]`` settings (roadmap 19.4).

Example::

    [brokers.ibkr]
    allow_live = false

    [brokers.ibkr.gateways.paper]
    host = "ib-gateway-paper"
    port = 4004
    mode = "paper"
    portfolios = ["pf_default"]

    [brokers.ibkr.gateways.live]
    host = "ib-gateway-live"
    port = 4003
    mode = "live"
    portfolios = ["pf_live"]
    account_id = "U1234567"   # the expected account, not a secret

    # another person's own IBKR login: its own gateway container
    # (deploy/compose.yaml profile ibkr-2-live), serving only their books
    [brokers.ibkr.gateways.login2_live]
    host = "ib-gateway-2-live"
    port = 4003
    mode = "live"
    owner = "usr_..."          # their Stonks user id
    portfolios = ["pf_..."]

Only non-secret settings live here. A username, password or token in TOML
is refused: the IBKR login lives in the gateway's Docker secret files, and
the optional Flex token comes from ``STONKS_IBKR_FLEX_TOKEN``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stonks.execution.fx_conversion import FxConversionSettings

GatewayMode = Literal["paper", "live"]

#: Keys that would hold a credential. Never accepted from TOML.
_SECRET_KEYS = ("username", "user_id", "password", "flex_token", "token")


def _refuse_secrets(data: Any, where: str) -> Any:
    if not isinstance(data, dict):
        return data
    table = cast("dict[str, Any]", data)
    found = [k for k in _SECRET_KEYS if k in table]
    if found:
        for key in found:
            table[key] = "**********"
        names = ", ".join(f"{where}.{k}" for k in found)
        raise ValueError(
            f"{names} must not be set in config: the IBKR login lives in the gateway's "
            "Docker secret files and the Flex token in STONKS_IBKR_FLEX_TOKEN"
        )
    return table


class IbkrGatewayConfig(BaseModel):
    """One IB Gateway container Stonks can reach."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    host: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    mode: GatewayMode
    #: The portfolios that trade through this gateway. A long outage pauses
    #: their auto subscriptions, and alerts go to their owners.
    portfolios: list[str] = Field(default_factory=list)
    #: The account the gateway must be logged in to (``DU...`` for paper,
    #: ``U...`` for live). Checked by the adapter on connect (19.2).
    account_id: str | None = None
    #: ``cash`` trades long only. ``margin`` may short, each opening sell
    #: checked against IBKR's locate first (roadmap 19.3).
    account_type: Literal["cash", "margin"] = "cash"
    #: The Stonks user id whose IBKR login this gateway holds (one gateway
    #: container per login, REQ-EXEC-CONN-10). When set, the gateway serves
    #: only that person's portfolios. ``None``: the admin's shared gateway.
    owner: str | None = Field(default=None, min_length=1)
    #: A gateway set up for a person's own login and waiting for them
    #: (REQ-EXEC-CONN-10). Whoever takes it in the console becomes its owner
    #: (``connections/gateway_claims.py``). Until then it serves nobody.
    claimable: bool = False

    @property
    def spare(self) -> bool:
        """Waiting for a person: never probed, offered or traded through."""
        return self.claimable and self.owner is None

    @model_validator(mode="before")
    @classmethod
    def _no_secrets(cls, data: Any) -> Any:
        return _refuse_secrets(data, "brokers.ibkr.gateways.<name>")

    @model_validator(mode="after")
    def _a_claim_names_the_person(self) -> IbkrGatewayConfig:
        if self.claimable and (self.owner or self.account_id or self.portfolios):
            raise ValueError(
                "a claimable gateway names no owner, account_id or portfolios: "
                "the person who takes it brings them"
            )
        return self

    @model_validator(mode="after")
    def _account_matches_mode(self) -> IbkrGatewayConfig:
        acct = self.account_id
        if acct is None:
            return self
        paper = acct.upper().startswith("DU")
        if self.mode == "paper" and not paper:
            raise ValueError("a paper gateway's account_id starts with DU")
        if self.mode == "live" and paper:
            raise ValueError("a live gateway cannot use a paper (DU) account_id")
        return self


class IbkrClientIds(BaseModel):
    """The fixed TWS API client id of each process role."""

    model_config = ConfigDict(extra="forbid")

    tick: int = Field(default=11, ge=0)
    sync: int = Field(default=12, ge=0)
    health: int = Field(default=13, ge=0)
    #: The reconciliation checks (roadmap 19.5).
    reconcile: int = Field(default=14, ge=0)
    #: Live prices for the streaming source (roadmap 21.1). Read only.
    stream: int = Field(default=15, ge=0)
    #: The API process: the kill switch and manual orders (roadmap 19.17).
    #: Its own id, so it connects while a tick holds the tick's.
    api: int = Field(default=16, ge=0)

    @model_validator(mode="after")
    def _distinct(self) -> IbkrClientIds:
        ids = self.model_dump()
        if len(set(ids.values())) != len(ids):
            raise ValueError(f"[brokers.ibkr.client_ids] must all differ, got {ids}")
        return self


class IbkrHealthSettings(BaseModel):
    """How the ``broker_health`` job judges a gateway (roadmap 19.4)."""

    model_config = ConfigDict(extra="forbid")

    #: Seconds a probe may take before the gateway counts as down.
    probe_timeout_seconds: float = Field(default=2.0, gt=0)
    #: ``login`` logs in through the adapter and checks the account (19.2).
    #: ``socket`` only checks that the API port accepts a connection.
    probe: Literal["login", "socket"] = "login"
    #: Failed checks in a row before the owners get a high-urgency push.
    alert_after_failures: int = Field(default=2, ge=1)
    #: Trading sessions the gateway may stay down before the auto
    #: subscriptions of its portfolios pause (resume needs a second factor).
    #: A real fault (login refused, wrong account) pauses at once.
    pause_after_sessions: int = Field(default=2, ge=1)
    #: The exchange calendar that counts sessions.
    calendar: str = "XNYS"


class IbkrEfficiencySettings(BaseModel):
    """``[brokers.ibkr.efficiency]``: the Order Efficiency Ratio alert
    (REQ-EXEC-BRK-16). IBKR divides a day's order messages by the executed
    orders plus one, and calls a ratio above 20 excessive."""

    model_config = ConfigDict(extra="forbid")

    #: IBKR's own limit.
    limit: float = Field(default=20.0, gt=0)
    #: The owner is told from this ratio on, before the limit.
    warn_ratio: float = Field(default=15.0, gt=0)
    #: No alert on a day with fewer messages: a book waiting for the open
    #: has sent its orders and filled none, and IBKR does not aim the rule
    #: at a few hundred orders.
    min_messages: int = Field(default=100, ge=1)

    @model_validator(mode="after")
    def _warns_before_the_limit(self) -> IbkrEfficiencySettings:
        if self.warn_ratio >= self.limit:
            raise ValueError("[brokers.ibkr.efficiency] warn_ratio must be below limit")
        return self


class IbkrOrderSettings(BaseModel):
    """How the adapter shapes orders (roadmap 19.2)."""

    model_config = ConfigDict(extra="forbid")

    #: The time in force of an order that names none. ``opg`` joins the
    #: opening auction, the fill the backtest assumes (P21).
    default_time_in_force: Literal["day", "opg"] = "opg"
    #: A paper gateway that refuses an opening-auction order for its time in
    #: force sends it again as a day order and records it, so the
    #: ``broker_paper`` gate report says the auction path was not proven
    #: (REQ-EXEC-BRK-19). A live gateway never falls back.
    paper_auction_fallback: bool = True
    #: A market order with a reference price goes out as a limit this far
    #: through the reference (the fat-finger band). 0 sends plain market
    #: orders for closes only.
    collar_bps: float = Field(default=100.0, ge=0.0, le=2000.0)
    #: The longest ``orderRef`` sent as the client id itself. Longer client
    #: ids go out as a stable hash. It must not exceed what the gateway
    #: keeps whole, which ``test_live_order_ref_max_length_is_measured``
    #: measures on a paper account (roadmap 19.16). 40 until that run
    #: records its value in ``docs/design/live-trading.md`` section 16.
    order_ref_max_length: int = Field(default=40, ge=24, le=128)
    #: The conversion before a buy in another currency than the account's
    #: base, for a portfolio whose profile says ``fx_policy = convert``
    #: (REQ-EXEC-SAFE-16): buffer, costs and how long to wait for the fill.
    fx_conversion: FxConversionSettings = Field(default_factory=FxConversionSettings)


class IbkrFlexSettings(BaseModel):
    """The optional Flex Web Service statement (roadmap 19.3). The query id
    is not a secret. The token comes only from ``STONKS_IBKR_FLEX_TOKEN``."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: The Activity Flex Query to run. ``None`` turns Flex off.
    query_id: str | None = None
    base_url: str = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService"
    timeout_seconds: float = Field(default=30.0, gt=0)
    #: Seconds between polls while IBKR generates the statement.
    poll_seconds: float = Field(default=5.0, ge=0)
    max_polls: int = Field(default=12, ge=1)
    #: A sync reuses a statement fetched this recently (Flex is slow and
    #: rate limited, and statements change once a day).
    refresh_hours: float = Field(default=6.0, gt=0)

    @model_validator(mode="before")
    @classmethod
    def _no_secrets(cls, data: Any) -> Any:
        return _refuse_secrets(data, "brokers.ibkr.flex")


class IbkrJournalSettings(BaseModel):
    """The broker event journal (roadmap 23.15): every gateway call the
    broker makes, with its raw answer or error, as JSON lines on disk for
    incident replay. Account ids are redacted. Off by default."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    #: One folder per gateway and process role under this one, one file per
    #: UTC day.
    dir: Path = Path("data/broker_journal")


class IbkrBrokerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: Real-money orders need this and a live stage. Off by default.
    allow_live: bool = False
    client_ids: IbkrClientIds = Field(default_factory=IbkrClientIds)
    #: The "Master API client ID" set in IB Gateway's API settings. That
    #: client sees every order, whichever client placed it. Unset means the
    #: tick's id, the setup ``deploy/ibkr/README.md`` asks for. The other
    #: clients read every open order with ``reqAllOpenOrders`` (19.17).
    master_client_id: int | None = Field(default=None, ge=0)
    connect_timeout_seconds: float = Field(default=5.0, gt=0)
    #: Seconds a request (a submit, a what-if) may take. A submit
    #: that times out leaves its order ``unknown`` until reconciliation.
    request_timeout_seconds: float = Field(default=10.0, gt=0)
    #: Seconds a quote snapshot may take. IBKR ends the snapshot of a quiet
    #: ticker about 11 seconds after the request. The tickers that answered
    #: by then are used and the others are left out.
    snapshot_timeout_seconds: float = Field(default=13.0, gt=0)
    #: Reconnect attempts (backoff with jitter, capped at 60 seconds) stop
    #: this many seconds after the first failure.
    reconnect_deadline_seconds: float = Field(default=120.0, gt=0)
    #: Cached contracts older than this are looked up again.
    contract_max_age_days: int = Field(default=7, ge=1)
    orders: IbkrOrderSettings = Field(default_factory=IbkrOrderSettings)
    gateways: dict[str, IbkrGatewayConfig] = Field(default_factory=dict[str, IbkrGatewayConfig])
    health: IbkrHealthSettings = Field(default_factory=IbkrHealthSettings)
    efficiency: IbkrEfficiencySettings = Field(default_factory=IbkrEfficiencySettings)
    flex: IbkrFlexSettings = Field(default_factory=IbkrFlexSettings)
    journal: IbkrJournalSettings = Field(default_factory=IbkrJournalSettings)

    @model_validator(mode="before")
    @classmethod
    def _no_secrets(cls, data: Any) -> Any:
        return _refuse_secrets(data, "brokers.ibkr")

    @property
    def master_id(self) -> int:
        """The master client id in force (the tick's when unset)."""
        if self.master_client_id is None:
            return self.client_ids.tick
        return self.master_client_id

    @model_validator(mode="after")
    def _one_gateway_per_portfolio(self) -> IbkrBrokerConfig:
        seen: dict[str, str] = {}
        for name, gw in self.gateways.items():
            for pid in gw.portfolios:
                if pid in seen:
                    raise ValueError(
                        f"portfolio {pid!r} is listed on gateways {seen[pid]!r} and {name!r}"
                    )
                seen[pid] = name
        return self
