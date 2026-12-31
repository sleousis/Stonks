"""Settings onto an ``IbkrBroker`` (roadmap 19.2).

:func:`connect_ibkr` picks the gateway (by name, by the portfolio it
serves, or the only one), gives the process role its fixed API client id
(``[brokers.ibkr] client_ids``: tick 11, sync 12, health 13,
reconcile 14, stream 15, api 16), and wires the contract cache, the
``orderRef`` lookup and the portfolio's live stage (roadmap 19.9) to the
state DB when one is given. The broker knows the gateway's master client
id (``master_client_id``, the tick's by default) and can open a short
session under another Stonks client id to cancel an order that id placed
(roadmap 19.17). Nothing connects until the broker is first used, so a gateway that
is down fails that call, nothing else.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal, cast

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.types import Order
from stonks.execution.borrow import BorrowSource
from stonks.execution.brokers.base import AccountType, BrokerError, LiveTradingRefusedError
from stonks.execution.brokers.ibkr.borrow import IbkrBorrowSource
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.execution.brokers.ibkr.client import IbClient, IbEndpoint, IbOptionEvent
from stonks.execution.brokers.ibkr.contracts import (
    ContractResolver,
    InstrumentLookup,
    MemoryContractCache,
    SqliteContractCache,
)
from stonks.execution.brokers.ibkr.efficiency import CountingIbClient, EfficiencyRecorder
from stonks.execution.brokers.ibkr.flex import FlexClient
from stonks.execution.brokers.ibkr.orders import HASH_PREFIX, broker_ref
from stonks.execution.brokers.ibkr.settings import (
    IbkrBrokerConfig,
    IbkrGatewayConfig,
    IbkrOrderSettings,
)
from stonks.execution.brokers.ibkr.shared_sessions import ClientFactory, shared
from stonks.execution.brokers.ibkr.statements import statement_source
from stonks.execution.drift import BrokerStatement
from stonks.execution.fx_conversion import FxConversionSettings, FxFunding
from stonks.fx.stored import RateLookup, stored_rate_lookup
from stonks.options.live.gate import gate_lookup
from stonks.store.state import SqliteState

DEFAULT_ORDER_REF_MAX_LENGTH = IbkrOrderSettings().order_ref_max_length

Role = Literal["tick", "sync", "health", "reconcile", "stream", "api"]


def pick_gateway(
    config: IbkrBrokerConfig, *, gateway: str | None = None, portfolio_id: str | None = None
) -> tuple[str, IbkrGatewayConfig]:
    """The gateway named ``gateway``, else the one listing ``portfolio_id``,
    else the only one the admin set up (a person's own gateway serves only
    what it lists). Anything else is a configuration error."""
    if not config.gateways:
        raise BrokerError("no IB Gateway is configured ([brokers.ibkr.gateways])")
    if gateway is not None:
        found = config.gateways.get(gateway)
        if found is None or found.spare:
            raise BrokerError(f"no IB Gateway named {gateway!r} in [brokers.ibkr.gateways]")
        return gateway, found
    if portfolio_id is not None:
        for name, gw in sorted(config.gateways.items()):
            if portfolio_id in gw.portfolios:
                return name, gw
    ready = {name: gw for name, gw in config.gateways.items() if not gw.claimable}
    if len(ready) == 1:
        return next(iter(ready.items()))
    raise BrokerError(
        f"several IB Gateways are configured and none lists portfolio {portfolio_id!r}"
    )


def endpoint_for(config: IbkrBrokerConfig, gateway: IbkrGatewayConfig, role: Role) -> IbEndpoint:
    """The endpoint of a process role. The health probe tries once, within
    ``[brokers.ibkr.health] probe_timeout_seconds``, and only reads."""
    health = role == "health"
    probe_timeout = config.health.probe_timeout_seconds
    return IbEndpoint(
        host=gateway.host,
        port=gateway.port,
        client_id=getattr(config.client_ids, role),
        connect_timeout=probe_timeout if health else config.connect_timeout_seconds,
        request_timeout=probe_timeout if health else config.request_timeout_seconds,
        snapshot_timeout=config.snapshot_timeout_seconds,
        reconnect_deadline=0.0 if health else config.reconnect_deadline_seconds,
        readonly=health or role == "stream",
    )


def owner_sessions(
    config: IbkrBrokerConfig, endpoint: IbEndpoint, client_factory: ClientFactory
) -> Callable[[int], IbClient | None]:
    """A client under another Stonks client id, to cancel an order that id
    placed. One try: a busy id means that process is running. Ids
    outside ``client_ids`` (TWS's 0, someone else's) get ``None``."""
    ours = set(config.client_ids.model_dump().values()) - {endpoint.client_id}

    def open_as(client_id: int) -> IbClient | None:
        if client_id not in ours:
            return None
        return client_factory(replace(endpoint, client_id=client_id, reconnect_deadline=0.0))

    return open_as


def counted_sessions(client_factory: ClientFactory, recorder: EfficiencyRecorder) -> ClientFactory:
    """``client_factory`` whose clients count their order messages."""

    def open_client(endpoint: IbEndpoint) -> IbClient:
        return cast(IbClient, CountingIbClient(client_factory(endpoint), recorder))

    return open_client


def default_client_factory(endpoint: IbEndpoint) -> IbClient:
    from stonks.execution.brokers.ibkr.ib_async_client import IbAsyncClient

    return IbAsyncClient(endpoint)


#: A combo leg's client id: ``<combo id>:<leg index>``.
_LEG_ID = re.compile(r"^(?P<combo>.+):\d+$")


def order_ref_lookup(
    state: SqliteState, max_length: int = DEFAULT_ORDER_REF_MAX_LENGTH
) -> Callable[[str], str | None]:
    """Our client id for an ``orderRef`` sent earlier: ``orders.broker_ref``
    when a writer stored it, else the ledger client id (or the combo id of a
    combo leg) whose hashed reference it is. The hashes are built once per
    ledger row and kept, so a later process maps every execution and open
    order of a long client id back to its order."""
    hashed: dict[str, str] = {}
    seen = {"rowid": 0}

    def lookup(ref: str) -> str | None:
        rows = state.sql("SELECT client_id FROM orders WHERE broker_ref = ? LIMIT 1", [ref])
        if rows:
            return str(rows[0]["client_id"])
        if not ref.startswith(HASH_PREFIX):
            return None
        if ref not in hashed:
            for row in state.sql(
                "SELECT rowid, client_id FROM orders WHERE rowid > ? ORDER BY rowid",
                [seen["rowid"]],
            ):
                seen["rowid"] = int(row["rowid"])
                client_id = str(row["client_id"])
                leg = _LEG_ID.match(client_id)
                for candidate in (client_id, leg.group("combo") if leg else None):
                    if candidate and len(candidate) > max_length:
                        hashed.setdefault(broker_ref(candidate, max_length), candidate)
        return hashed.get(ref)

    return lookup


def stage_lookup(state: SqliteState, portfolio_id: str) -> Callable[[], str | None]:
    """The portfolio's live stage, read at each call (``None`` before
    migration 037 or for an unknown portfolio)."""
    from stonks.production.live.stages import get_stage, stages_enabled

    def lookup() -> str | None:
        if not stages_enabled(state):
            return None
        rows = state.sql("SELECT 1 FROM portfolios WHERE id = ?", [portfolio_id])
        return get_stage(state, portfolio_id) if rows else None

    return lookup


def check_gateway_owner(
    state: SqliteState, name: str, gw: IbkrGatewayConfig, portfolio_id: str | None
) -> None:
    """A gateway that names its owner (one person's own IBKR login,
    REQ-EXEC-CONN-10) serves only that person's portfolios. Raises
    ``LiveTradingRefusedError`` before any connection is made."""
    if gw.owner is None:
        return
    pids = [portfolio_id] if portfolio_id is not None else list(gw.portfolios)
    for pid in pids:
        rows = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [pid])
        if rows and rows[0]["owner_id"] != gw.owner:
            raise LiveTradingRefusedError(
                f"IB Gateway {name!r} holds another person's IBKR login: it never serves"
                f" portfolio {pid!r}"
            )


def auction_fallback_recorder(
    state: SqliteState, portfolio_id: str
) -> Callable[[Order, str], object]:
    """Writes an ``audit_log`` row for each opening-auction order a paper
    gateway refused and that went out as a day order (REQ-EXEC-BRK-19). The
    ``live_small`` gate report reads them."""
    from stonks.accounts.audit import AuditLog
    from stonks.production.live.gates import AUCTION_FALLBACK_ACTION

    def record(order: Order, detail: str) -> int:
        return AuditLog(state).record(
            "system:ibkr",
            AUCTION_FALLBACK_ACTION,
            "order",
            order.client_id,
            portfolio_id=portfolio_id,
            details={"ticker": order.ticker, "error": detail, "sent_as": "day"},
        )

    return record


#: The audit log action of a currency conversion before a buy.
FX_CONVERSION_ACTION = "broker.fx_conversion"


def fx_funding_for(
    state: SqliteState,
    portfolio_id: str,
    settings: FxConversionSettings,
    fallback_rate: RateLookup | None = None,
) -> FxFunding | None:
    """The conversion before a buy for ``portfolio_id`` when its account
    profile says ``fx_policy = convert`` (REQ-EXEC-SAFE-16), else ``None``.
    ``fallback_rate`` sizes it while IBKR has no quote for the pair.
    Each conversion is an ``audit_log`` row, which is never pruned
    (REQ-EXEC-ORD-11)."""
    from stonks.accounts.audit import AuditLog
    from stonks.accounts.rules.profiles import get_profile

    profile = get_profile(state, portfolio_id)
    if profile is None or profile.fx_policy != "convert":
        return None

    def record(facts: Mapping[str, Any]) -> int:
        details = dict(facts)
        return AuditLog(state).record(
            "system:ibkr",
            FX_CONVERSION_ACTION,
            "order",
            str(details.get("client_id", "")),
            portfolio_id=portfolio_id,
            details=details,
        )

    return FxFunding(
        base_currency=profile.base_currency,
        settings=settings,
        fallback_rate=fallback_rate,
        record=record,
    )


def connect_ibkr(
    config: IbkrBrokerConfig,
    *,
    gateway: str | None = None,
    portfolio_id: str | None = None,
    role: Role = "tick",
    state: SqliteState | None = None,
    lookup: InstrumentLookup | None = None,
    account_type: AccountType | None = None,
    clock: Clock = SYSTEM_CLOCK,
    client_factory: ClientFactory | None = None,
    borrow_fees: BorrowSource | None = None,
    option_event_reader: Callable[[], Sequence[IbOptionEvent]] | None = None,
    statement_reader: Callable[[], Sequence[BrokerStatement]] | None = None,
    lake_path: str | Path | None = None,
) -> IbkrBroker:
    """``account_type`` defaults to the gateway's. A margin account may
    short: its broker checks each opening sell against IBKR's locate
    (``IbkrBorrowSource``), with fees from ``borrow_fees`` (the lake's
    ``borrow_rates``, say) when given.

    Options (roadmap 17.8): with a state DB and a served portfolio, the
    broker reads the portfolio's live options gate at each option order
    (``[production.options] live``, its stage and its approval level).
    Without them no option order may open. ``option_event_reader`` adds
    the Flex statement's assignments, exercises and expiries.

    ``statement_reader`` reads the account's statements, for fills that
    happened while Stonks was off for days. It defaults to the Flex query
    when one is configured (``[brokers.ibkr.flex]``).

    ``lake_path`` names the lake whose stored rates size a currency
    conversion while IBKR has no quote for the pair. Every broker that may
    buy passes it. Without it such a buy is refused.

    The gateway session is shared with every other broker of this process
    on the same client id (``shared_sessions.py``). Closing the broker gives
    it back, so whoever opens one closes it."""
    gateway_name, gw = pick_gateway(config, gateway=gateway, portfolio_id=portfolio_id)
    kind: AccountType = account_type or gw.account_type
    served = portfolio_id or (gw.portfolios[0] if len(gw.portfolios) == 1 else None)
    if state is not None:
        check_gateway_owner(state, gateway_name, gw, served)
    endpoint = endpoint_for(config, gw, role)
    client_factory = shared(client_factory or default_client_factory)
    client = client_factory(endpoint)
    if config.journal.enabled:
        from stonks.execution.brokers.ibkr.journal import FileJournal, JournalingIbClient

        folder = config.journal.dir / gateway_name / role
        client = cast(
            IbClient, JournalingIbClient(client, FileJournal(folder, clock=clock), clock=clock)
        )
    recorder: EfficiencyRecorder | None = None
    session_factory = client_factory
    if state is not None and not endpoint.readonly:
        # REQ-EXEC-BRK-16: every order message counts towards IBKR's ratio,
        # a cancel under another Stonks client id too
        recorder = EfficiencyRecorder(state, gateway_name, clock=clock)
        client = cast(IbClient, CountingIbClient(client, recorder))
        session_factory = counted_sessions(client_factory, recorder)
    cache = SqliteContractCache(state) if state is not None else MemoryContractCache()
    resolver = ContractResolver(
        client,
        cache=cache,
        lookup=lookup,
        clock=clock,
        max_age=timedelta(days=config.contract_max_age_days),
    )
    if statement_reader is None and state is not None and not endpoint.readonly:
        flex = FlexClient.from_env(config.flex)
        statement_reader = statement_source(flex) if flex is not None else None
    broker = IbkrBroker(
        client,
        mode=gw.mode,
        account_id=gw.account_id,
        allow_live=config.allow_live,
        resolver=resolver,
        order_settings=config.orders,
        account_type=kind,
        allow_short=kind == "margin",
        ref_lookup=(
            order_ref_lookup(state, config.orders.order_ref_max_length)
            if state is not None
            else None
        ),
        stage_lookup=(
            stage_lookup(state, served) if state is not None and served is not None else None
        ),
        clock=clock,
        client_id=endpoint.client_id,
        master_client_id=config.master_id,
        owner_client=None
        if endpoint.readonly
        else owner_sessions(config, endpoint, session_factory),
        portfolios=gw.portfolios,
        options_gate=(
            gate_lookup(state, served) if state is not None and served is not None else None
        ),
        option_event_reader=option_event_reader,
        statement_reader=statement_reader,
        on_auction_fallback=(
            auction_fallback_recorder(state, served)
            if state is not None and served is not None
            else None
        ),
        fx_funding=(
            fx_funding_for(
                state,
                served,
                config.orders.fx_conversion,
                stored_rate_lookup(lake_path, clock) if lake_path is not None else None,
            )
            if state is not None and served is not None
            else None
        ),
    )
    if recorder is not None:
        recorder.account = lambda: broker.checked_account
    if kind == "margin":
        broker.borrow = IbkrBorrowSource(broker, fees=borrow_fees)
    return broker
