"""The steps on the path to real money that Stonks cannot see
(REQ-LEAD-START-2).

Some of the way to a first real order happens at the broker, out of
Stonks' sight: the account is approved and funded, a second username for
Stonks exists, its login is approved on a phone, market data and trading
permissions are on, and the broker's own order limits are set. Each step
has a guide, and the portfolio's owner ticks it when it is done. A tick is
stored with its date and who gave it, one row per tick or untick, never
changed (``live_path_steps``). The latest row per step wins.

A tick is the owner's own word. It never opens a gate: the gates check
what Stonks can see.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.store.state import SqliteState

TABLE = "live_path_steps"


@dataclass(frozen=True)
class OwnerStepSpec:
    key: str
    title: str
    #: What the owner does, in one sentence.
    detail: str
    #: The guide, a path in the docs of this install.
    guide: str


#: The steps, in the order a person usually does them.
OWNER_STEPS: tuple[OwnerStepSpec, ...] = (
    OwnerStepSpec(
        "account_funded",
        "Broker account approved and funded",
        "Your broker approved the account and the money you will trade is in it.",
        "docs/design/live-trading.md#10-what-the-owner-must-provide",
    ),
    OwnerStepSpec(
        "second_username",
        "A second username for Stonks",
        "A username of its own for Stonks, with trading rights, so your own login stays yours.",
        "deploy/ibkr/README.md#a-dedicated-username",
    ),
    OwnerStepSpec(
        "phone_approval",
        "Login approval on your phone",
        "The broker's phone app approves that username's login, every week.",
        "deploy/ibkr/README.md#the-weekly-login",
    ),
    OwnerStepSpec(
        "market_data",
        "Market data",
        "Price data for each market you trade is on for that username, as a private person.",
        "docs/design/live-trading.md#10-what-the-owner-must-provide",
    ),
    OwnerStepSpec(
        "trading_permissions",
        "Trading permissions",
        "The account may trade what your strategies buy, in each market they buy it.",
        "docs/design/live-trading.md#10-what-the-owner-must-provide",
    ),
    OwnerStepSpec(
        "order_limits",
        "The broker's own order limits",
        "The broker's limits per order are set at or below the limits Stonks keeps.",
        "deploy/ibkr/README.md#order-precautions-stay-bypassed",
    ),
)

_BY_KEY = {s.key: s for s in OWNER_STEPS}


@dataclass(frozen=True)
class OwnerStep:
    key: str
    title: str
    detail: str
    guide: str
    done: bool
    #: When the latest tick or untick was given (``None``: never touched).
    at: datetime | None = None


class UnknownStepError(KeyError):
    pass


def owner_steps(state: SqliteState, portfolio_id: str) -> tuple[OwnerStep, ...]:
    """Every step with the owner's latest tick."""
    rows = state.sql(
        f"SELECT step, done, created_at FROM {TABLE} WHERE portfolio_id = ?"
        " AND id IN (SELECT MAX(id) FROM live_path_steps WHERE portfolio_id = ? GROUP BY step)",
        [portfolio_id, portfolio_id],
    )
    latest = {r["step"]: r for r in rows}
    out: list[OwnerStep] = []
    for spec in OWNER_STEPS:
        row = latest.get(spec.key)
        out.append(
            OwnerStep(
                key=spec.key,
                title=spec.title,
                detail=spec.detail,
                guide=spec.guide,
                done=bool(row["done"]) if row is not None else False,
                at=datetime.fromisoformat(row["created_at"]) if row is not None else None,
            )
        )
    return tuple(out)


def tick_step(
    state: SqliteState,
    portfolio_id: str,
    step: str,
    *,
    done: bool,
    actor: str,
    clock: Clock = SYSTEM_CLOCK,
) -> tuple[OwnerStep, ...]:
    """Store the owner's tick (or untick) of ``step`` with its date."""
    if step not in _BY_KEY:
        raise UnknownStepError(step)
    state.execute(
        f"INSERT INTO {TABLE} (portfolio_id, step, done, actor, created_at) VALUES (?, ?, ?, ?, ?)",
        [portfolio_id, step, 1 if done else 0, actor, iso_now(clock)],
    )
    return owner_steps(state, portfolio_id)


def steps_left(steps: Sequence[OwnerStep]) -> list[str]:
    """The titles of the steps not ticked yet."""
    return [s.title for s in steps if not s.done]
