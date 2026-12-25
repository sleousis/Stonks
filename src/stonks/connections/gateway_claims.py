"""A person's own IBKR login on a gateway of their own (REQ-EXEC-CONN-10,
owner decision EXEC3).

The admin prepares spare gateways once: a container with its own secret
files (``deploy/compose.yaml``) and a ``[brokers.ibkr.gateways.<name>]``
entry with ``claimable = true``. A person takes one in the console and
names their IBKR account. From then on the gateway is theirs: its owner,
its account and its portfolios (the ones they linked through it) come from
the claim, laid over the settings by :func:`with_claims`.

- A spare gateway serves nobody: it is never probed, offered to connect or
  picked for an order.
- The claim holds the account number and never a login. The person types the
  login on the server (``deploy/scripts/ibkr-login.sh``), and every connect
  checks that the gateway is logged in to the claimed account.
- A released gateway stays out of use, since its container may still hold
  the person's login. The admin clears the secret files and offers the
  container again under a new name.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError as ModelError

from stonks.accounts import AuditLog, Scope
from stonks.connections.base import ConnectionInUse, ConnectionsError
from stonks.core.clock import SYSTEM_CLOCK
from stonks.execution.brokers.ibkr.settings import IbkrBrokerConfig, IbkrGatewayConfig
from stonks.store.state import SqliteState

TABLE = "gateway_claims"
PROVIDER = "ibkr"


@dataclass(frozen=True)
class GatewayClaim:
    gateway: str
    user_id: str
    account_id: str
    claimed_at: str
    released_at: str | None


def claims(state: SqliteState) -> dict[str, GatewayClaim]:
    """Every claim by gateway name, released ones too."""
    if not state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE]):
        return {}
    return {
        r["gateway"]: GatewayClaim(
            r["gateway"], r["user_id"], r["account_id"], r["claimed_at"], r["released_at"]
        )
        for r in state.sql(f"SELECT * FROM {TABLE}")
    }


def with_claims(config: IbkrBrokerConfig, state: SqliteState) -> IbkrBrokerConfig:
    """``config`` with each claimed gateway given to its person. The same
    object when no gateway can be claimed."""
    if not any(gw.claimable for gw in config.gateways.values()):
        return config
    held = {name: c for name, c in claims(state).items() if c.released_at is None}
    # only the admin's own lists: a claim may already be laid over ``config``
    listed = {pid for gw in config.gateways.values() if not gw.claimable for pid in gw.portfolios}
    gateways: dict[str, IbkrGatewayConfig] = {}
    for name, gw in config.gateways.items():
        claim = held.get(name) if gw.claimable else None
        if claim is not None:
            portfolios = [p for p in _linked(state, claim) if p not in listed]
            gw = gw.model_copy(
                update={
                    "owner": claim.user_id,
                    "account_id": claim.account_id,
                    "portfolios": portfolios,
                }
            )
            listed.update(portfolios)
        gateways[name] = gw
    return config.model_copy(update={"gateways": gateways})


def settings_with_claims(settings: Any) -> Any:
    """``settings`` with the claims of its state DB laid over the gateways."""
    ibkr = settings.brokers.ibkr
    path = Path(settings.state.path)
    if not any(gw.claimable for gw in ibkr.gateways.values()) or not path.exists():
        return settings
    with SqliteState(path) as state:
        claimed = with_claims(ibkr, state)
    brokers = settings.brokers.model_copy(update={"ibkr": claimed})
    return settings.model_copy(update={"brokers": brokers})


def _linked(state: SqliteState, claim: GatewayClaim) -> list[str]:
    """The person's portfolios linked to the claimed account."""
    return [
        str(r["id"])
        for r in state.sql(
            "SELECT p.id FROM portfolios p JOIN broker_connections c"
            " ON c.id = p.broker_connection_id WHERE p.owner_id = ? AND c.user_id = ?"
            " AND c.provider = ? AND p.external_account_id = ? AND p.status <> 'archived'"
            " ORDER BY p.created_at, p.id",
            [claim.user_id, claim.user_id, PROVIDER, claim.account_id],
        )
    ]


def spare_gateways(config: IbkrBrokerConfig, state: SqliteState) -> dict[str, IbkrGatewayConfig]:
    """The gateways anyone may still take. A released one is not."""
    taken = claims(state)
    return {n: gw for n, gw in config.gateways.items() if gw.claimable and n not in taken}


def usable_gateways(config: IbkrBrokerConfig, user_id: str | None) -> list[str]:
    """The gateways a person may connect to (``config`` with its claims):
    the admin's shared ones and their own."""
    return sorted(
        name for name, gw in config.gateways.items() if not gw.spare and gw.owner in (None, user_id)
    )


def claim_gateway(
    state: SqliteState,
    scope: Scope,
    config: IbkrBrokerConfig,
    gateway: str,
    account_id: str,
    *,
    clock: Callable[[], datetime] = lambda: SYSTEM_CLOCK.now(),
) -> GatewayClaim:
    """Give the spare ``gateway`` to the caller for ``account_id``. One per
    person for paper and one for live, and one person per account."""
    if scope.user_id is None:
        raise ConnectionsError("only a person can take a gateway")
    spare = spare_gateways(config, state)
    gw = spare.get(gateway)
    if gw is None:
        raise ConnectionsError("that gateway is not free any more, pick another one")
    account = account_id.strip().upper()
    try:
        IbkrGatewayConfig(host=gw.host, port=gw.port, mode=gw.mode, account_id=account)
    except ModelError:
        want = "a paper account, its number starts with DU" if gw.mode == "paper" else "a live one"
        raise ConnectionsError(f"this gateway is for {want}") from None
    stamp = clock().astimezone(UTC).isoformat(timespec="seconds")
    with state.transaction():
        for name, claim in claims(state).items():
            other = config.gateways.get(name)
            if claim.released_at is not None or other is None:
                continue
            if claim.user_id == scope.user_id and other.mode == gw.mode:
                raise ConnectionInUse(f"you already have a {gw.mode} gateway of your own")
            if claim.account_id == account:
                raise ConnectionInUse("that account already has a gateway")
        try:
            state.execute(
                f"INSERT INTO {TABLE} (gateway, user_id, account_id, claimed_at)"
                " VALUES (?, ?, ?, ?)",
                [gateway, scope.user_id, account, stamp],
            )
        except sqlite3.IntegrityError:
            raise ConnectionInUse("someone else just took that gateway") from None
        AuditLog(state).record(
            scope.actor, "gateway.claim", "ibkr_gateway", gateway, details={"mode": gw.mode}
        )
    return GatewayClaim(gateway, scope.user_id, account, stamp, None)


def release_gateway(
    state: SqliteState,
    scope: Scope,
    gateway: str,
    *,
    clock: Callable[[], datetime] = lambda: SYSTEM_CLOCK.now(),
) -> bool:
    """End the caller's claim. ``False`` when it is not theirs. Refused while
    a portfolio still reads the account."""
    claim = claims(state).get(gateway)
    if claim is None or claim.released_at is not None or claim.user_id != scope.user_id:
        return False
    if _linked(state, claim):
        raise ConnectionInUse("disconnect the broker connection that uses this gateway first")
    with state.transaction():
        state.execute(
            f"UPDATE {TABLE} SET released_at = ? WHERE gateway = ?",
            [clock().astimezone(UTC).isoformat(timespec="seconds"), gateway],
        )
        AuditLog(state).record(scope.actor, "gateway.release", "ibkr_gateway", gateway)
    return True
