"""The starter set (complexity audit F19): a few simple, well-understood
strategies and a small liquid trading universe, so a fresh install is never
empty and new traders have something to watch from day one.

Each starter is registered **On trial** (``shadow``) through the normal
registry, so it runs its own test book every trading run and must pass the
go-live check (or an audited override) before it trades for anyone who
follows it. Nothing here approves a strategy. Installing is idempotent:
starters already registered (in any status, retired included) are skipped.

The trading universe is only set when none is configured: it is written as
a console override of ``production.universe`` (``stonks.config_overrides``),
so the admin sees it, changes it or resets it in Settings.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

#: Liquid US-listed ETFs across stocks, bonds, gold and real estate: enough
#: breadth for a momentum and a trend strategy, few enough to load fast.
STARTER_UNIVERSE: tuple[str, ...] = (
    "SPY.US",
    "QQQ.US",
    "IWM.US",
    "EFA.US",
    "EEM.US",
    "TLT.US",
    "IEF.US",
    "GLD.US",
    "VNQ.US",
    "XLE.US",
)

#: Actor written to the registry's history for an install the shell runs.
STARTER_REASON = "Starter strategy: a simple, well-known reference installed with Stonks"


@dataclass(frozen=True)
class StarterSpec:
    id: str
    class_path: str
    title: str
    summary: str
    params: dict[str, Any] = field(default_factory=dict)


STARTERS: tuple[StarterSpec, ...] = (
    StarterSpec(
        id="starter_buy_and_hold",
        class_path="stonks.strategies.examples.buy_and_hold:BuyAndHold",
        title="Starter: buy and hold the S&P 500",
        summary="Buys SPY once and holds it. The yardstick every other strategy must beat.",
        params={"ticker": "SPY.US", "allocation": 1.0},
    ),
    StarterSpec(
        id="starter_trend",
        class_path="stonks.strategies.examples.ewmac_trend:EWMACTrend",
        title="Starter: trend following",
        summary="Holds funds whose moving averages point up and steps aside when they turn down.",
    ),
    StarterSpec(
        id="starter_momentum",
        class_path="stonks.strategies.examples.momentum:Momentum",
        title="Starter: momentum",
        summary="Holds the fund that rose most over the last six months, skipping the last month.",
    ),
)

#: The European set (REQ-LEAD-START-4): UCITS funds listed on Xetra, each
#: domiciled in the EEA, so an EU retail client may buy every one of them
#: (the key information document rule, ``priips_kid``). One per US fund's
#: role where one exists: US large caps, Nasdaq 100, world, emerging
#: markets, Europe, the euro area, government bonds, inflation-linked
#: bonds, property and gold.
STARTER_ISINS_EU: dict[str, str] = {
    "SXR8.XETRA": "IE00B5BMR087",
    "SXRV.XETRA": "IE00B53SZB19",
    "EUNL.XETRA": "IE00B4L5Y983",
    "IS3N.XETRA": "IE00BKM4GZ66",
    "EXSA.XETRA": "DE0002635307",
    "SXRT.XETRA": "IE00B53L3W79",
    "EUNH.XETRA": "IE00B4WXJJ64",
    "IBCI.XETRA": "IE00B0M62X26",
    "IQQ6.XETRA": "IE00B1FZS350",
    "4GLD.XETRA": "DE000A0S9GB0",
}
STARTER_UNIVERSE_EU: tuple[str, ...] = tuple(STARTER_ISINS_EU)

STARTERS_EU: tuple[StarterSpec, ...] = (
    StarterSpec(
        id="starter_buy_and_hold_eu",
        class_path="stonks.strategies.examples.buy_and_hold:BuyAndHold",
        title="Starter: buy and hold the S&P 500 (European fund)",
        summary=(
            "Buys a European fund that holds the S&P 500 once and holds it. The yardstick"
            " every other strategy must beat."
        ),
        params={"ticker": "SXR8.XETRA", "allocation": 1.0},
    ),
    *(s for s in STARTERS if s.id != "starter_buy_and_hold"),
)

StarterSetId = Literal["us", "eu"]


@dataclass(frozen=True)
class StarterSet:
    id: StarterSetId
    title: str
    universe: tuple[str, ...]
    starters: tuple[StarterSpec, ...]


#: The sets a new install chooses from. ``us`` is the default.
STARTER_SETS: dict[StarterSetId, StarterSet] = {
    "us": StarterSet("us", "US funds", STARTER_UNIVERSE, STARTERS),
    "eu": StarterSet(
        "eu",
        "European funds an EU retail client may buy",
        STARTER_UNIVERSE_EU,
        STARTERS_EU,
    ),
}

_BY_ID = {s.id: s for st in STARTER_SETS.values() for s in st.starters}


def starter_info(strategy_id: str) -> StarterSpec | None:
    """The starter behind ``strategy_id``, or ``None`` for any other strategy."""
    return _BY_ID.get(strategy_id)


@dataclass(frozen=True)
class StarterInstall:
    registered: tuple[str, ...]
    skipped: tuple[str, ...]
    #: The universe written as the trading universe, or ``None`` when one
    #: was already configured or the caller may not set it (left alone).
    universe: tuple[str, ...] | None


def install_starters(
    state: Any,
    registry: Any,
    *,
    actor: str,
    current_universe: Any,
    set_universe: bool = True,
    starter_set: StarterSetId = "us",
) -> StarterInstall:
    """Register every missing starter of ``starter_set`` On trial and, when
    ``set_universe`` and ``current_universe`` is empty, store the set's
    universe as the trading universe override. Never changes a strategy's
    status."""
    chosen = STARTER_SETS[starter_set]
    from stonks.config_overrides import OverrideStore
    from stonks.lab.catalog import load_strategy_class

    registered: list[str] = []
    skipped: list[str] = []
    for spec in chosen.starters:
        if state.sql("SELECT 1 FROM strategies WHERE id = ?", [spec.id]):
            skipped.append(spec.id)
            continue
        strategy = load_strategy_class(spec.class_path)(dict(spec.params))  # type: ignore[call-arg]
        registry.register(strategy, reports=[], strategy_id=spec.id, created_by="starter")
        registry.record_intervention(
            "config", actor=actor, reason=STARTER_REASON, strategy_id=spec.id
        )
        registered.append(spec.id)
    universe: tuple[str, ...] | None = None
    if set_universe and not current_universe:
        universe = chosen.universe
        OverrideStore(state).set(
            "production.universe",
            list(universe),
            actor=actor,
            reason=f"Starter set ({chosen.title}): a small liquid trading universe",
        )
    return StarterInstall(tuple(registered), tuple(skipped), universe)
