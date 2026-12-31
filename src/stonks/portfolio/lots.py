"""Order sizes rounded to tradable lots (roadmap 23.1, P21).

Most brokers trade whole shares of a stock. A backtest that buys 2.7
shares measures a book no one can hold, and a small account skips or
rounds most of its orders. The lot rule sizes every order to the lots the
broker takes, in the one order pipeline the backtest, the paper books and
the live books share (:func:`stonks.portfolio.pipeline.build_orders`), so
all three trade the same shares.

A **lot profile** says, per asset class, whether orders are whole lots or
fractional. Profiles live in a registry (:data:`LOT_PROFILES`):

- ``fractional``: no rounding (the default, and today's behaviour);
- ``whole_shares``: whole lots for equities, bonds and commodities,
  fractional crypto. IBKR works this way (its crypto trades in fractions);
- ``whole``: whole lots for every asset class.

A lot is one unit unless ``lot_sizes`` names another for a ticker (a
board lot of 100 on some exchanges). Option contract ids are left alone:
contracts are whole already.

The rule, per order, for a whole-lot asset class:

- a close of the whole position keeps its exact quantity, so a book never
  strands a fraction it already holds;
- every other quantity rounds **down** to whole lots, so an order never
  spends more cash or takes more risk than was decided;
- an order below one lot is skipped.

A crypto exchange takes nothing but its own steps and minimums, so its
answers are ``exact``: a close of the whole position is rounded down and
held to the smallest order as well (REQ-LEAD-COIN-11).

Which profile a book uses:

- backtests, the lab and paper books: ``[backtest.lots] profile``, one
  setting for all of them, so a paper book and its backtest stay in step
  (P21). It defaults to ``fractional`` so existing results do not move;
- live books: their broker's profile (:func:`broker_lot_profile`), since
  the broker only takes what it takes (IBKR: ``whole_shares``).

Set ``[backtest.lots] profile = "whole_shares"`` to test a strategy the
way an IBKR account will trade it.

**Per instrument** (REQ-LEAD-BUY-7). A broker that knows its own trading
rules answers per instrument (:class:`LotSource`): whether it takes
fractions, the step a quantity rounds down to and the smallest order, in
units or in money (:class:`InstrumentLot`). That answer wins over the
profile for its instrument (:meth:`LotRule.with_instruments`). A live book
asks its broker for every ticker it may trade (:func:`book_lot_rule`), and
an instrument the broker gave no answer for trades in whole shares, as does
every instrument when the broker fails to answer. eToro answers from its
eligibility rules, so a live eToro book buys the fractions eToro accepts.

:class:`LotStats` gathers what the rounding did over a backtest: orders
rounded and skipped, the weight lost to rounding (drift), and the
**minimum capital**: the book size at which a chosen share
(``min_capital_quantile``, 95% by default) of the opening orders buys at
least one lot. An order for ``q`` shares decided on a book worth ``E``
needs ``E * lot / q`` to buy one lot, whatever the price. The figure is
measured against ``min_capital_profile`` (``whole_shares`` by default)
even when the orders themselves stay fractional.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal, Protocol, runtime_checkable

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator

from stonks.core.options import is_option_id
from stonks.core.types import Order
from stonks.logging import get_logger

_log = get_logger("stonks.portfolio.lots")
#: Tolerance for float noise: 2.9999999999 shares is three shares.
_EPS = 1e-9


@dataclass(frozen=True)
class LotProfile:
    name: str
    #: Asset classes sized to whole lots; every other class is fractional.
    whole: frozenset[str]
    description: str = ""


#: Lot profiles by name. A new profile is one :func:`register_profile` call.
LOT_PROFILES: dict[str, LotProfile] = {}


def register_profile(profile: LotProfile) -> LotProfile:
    LOT_PROFILES[profile.name] = profile
    return profile


register_profile(LotProfile("fractional", frozenset(), "No rounding: any fraction trades."))
register_profile(
    LotProfile(
        "whole_shares",
        frozenset({"equity", "bond", "commodity"}),
        "Whole lots for stocks, bonds and commodities, fractional crypto (IBKR).",
    )
)
register_profile(
    LotProfile(
        "whole",
        frozenset({"equity", "bond", "commodity", "crypto"}),
        "Whole lots for every asset class.",
    )
)

#: The lot profile of each live broker. A broker not named here gets
#: ``whole_shares``: every broker takes whole shares.
BROKER_LOT_PROFILES: dict[str, str] = {
    "ibkr": "whole_shares",
    # eToro answers per instrument (``EtoroBroker.lot_specs``); an
    # instrument it gives no answer for trades in whole shares.
    "etoro": "whole_shares",
    # Alpaca takes fractional shares (market and day orders) and crypto.
    "alpaca": "fractional",
}


def broker_lot_profile(broker_kind: str) -> str | None:
    """The profile a live book at ``broker_kind`` must use; ``None`` for the
    simulated broker (it follows ``[backtest.lots]``)."""
    if broker_kind == "simulated":
        return None
    return BROKER_LOT_PROFILES.get(broker_kind, "whole_shares")


@dataclass(frozen=True)
class InstrumentLot:
    """How one instrument trades at one broker (REQ-LEAD-BUY-7).

    ``fractional``: parts of a unit trade. ``step``: a quantity rounds down
    to a multiple of it (``None`` with fractions: any fraction; a whole
    instrument's step is its lot, 1 by default). ``min_quantity`` and
    ``min_notional`` are the smallest order in units and in money (the
    instrument's own currency); a smaller order is skipped."""

    fractional: bool
    step: float | None = None
    min_quantity: float | None = None
    min_notional: float | None = None
    #: A close of the whole position is rounded and held to the smallest
    #: order too. A crypto exchange refuses anything else (REQ-LEAD-COIN-11).
    exact: bool = False

    def __post_init__(self) -> None:
        for name in ("step", "min_quantity", "min_notional"):
            value = getattr(self, name)
            if value is not None and not (math.isfinite(value) and value > 0):
                raise ValueError(f"{name} must be positive, got {value!r}")
        if not self.fractional and self.step is None:
            object.__setattr__(self, "step", 1.0)

    @classmethod
    def whole(cls, lot: float = 1.0) -> InstrumentLot:
        return cls(fractional=False, step=lot)


@runtime_checkable
class LotSource(Protocol):
    """A broker that says how each instrument trades. Tickers it knows
    nothing about are left out of the answer (they trade whole)."""

    def lot_specs(self, tickers: Sequence[str]) -> Mapping[str, InstrumentLot]: ...


def _ask(
    broker: LotSource, tickers: Sequence[str], lot_sizes: Mapping[str, float]
) -> dict[str, InstrumentLot]:
    """The broker's answers for ``tickers``, whole shares where it has none."""
    try:
        answers = dict(broker.lot_specs(list(tickers)))
    except Exception as exc:  # a lookup failure must never stop a book
        _log.warning("lots.broker_answer_failed", error=type(exc).__name__)
        answers = {}
    return {t: answers.get(t) or InstrumentLot.whole(lot_sizes.get(t, 1.0)) for t in tickers}


def book_lot_rule(rule: LotRule, broker: object, tickers: Iterable[str] | None = None) -> LotRule:
    """``rule`` with the per-instrument answers of ``broker``. With
    ``tickers`` they are asked now; without, :meth:`LotRule.size` asks for
    the tickers of the orders it sizes only, so a book with a wide universe
    makes no call for tickers it does not trade. A broker that cannot
    answer leaves ``rule`` as it is; a ticker it gives no answer for, or
    every ticker when the answer fails, trades in whole shares (never more
    than the broker takes)."""
    if not isinstance(broker, LotSource):
        return rule
    if tickers is None:
        return replace(rule, source=broker)
    wanted = sorted(set(tickers))
    if not wanted:
        return rule
    return rule.with_instruments(_ask(broker, wanted, rule.lot_sizes))


def _known_profile(name: str) -> str:
    if name not in LOT_PROFILES:
        raise ValueError(f"unknown lot profile {name!r}; choose from {sorted(LOT_PROFILES)}")
    return name


class LotSettings(BaseModel):
    """``[backtest.lots]``: how backtests, the lab and paper books round
    order sizes to lots (see the module doc)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The profile of backtests, the lab and paper books.
    profile: str = "fractional"
    #: Lot size per ticker where it is not one unit.
    lot_sizes: dict[str, float] = Field(default_factory=dict)
    #: The profile the minimum capital figure is measured against.
    min_capital_profile: str = "whole_shares"
    #: Share of opening orders that must buy at least one lot.
    min_capital_quantile: float = Field(default=0.95, gt=0.0, le=1.0)

    @field_validator("profile", "min_capital_profile")
    @classmethod
    def _known(cls, name: str) -> str:
        return _known_profile(name)

    @field_validator("lot_sizes")
    @classmethod
    def _positive(cls, sizes: dict[str, float]) -> dict[str, float]:
        bad = {t: s for t, s in sizes.items() if not (math.isfinite(s) and s > 0)}
        if bad:
            raise ValueError(f"lot sizes must be positive: {bad}")
        return sizes

    def rule(self, profile: str | None = None) -> LotRule:
        """The rule of ``profile`` (default: this setting's ``profile``)."""
        name = _known_profile(profile or self.profile)
        return LotRule(LOT_PROFILES[name], dict(self.lot_sizes))


#: The smallest order that dropped one: an amount, or a value.
SkipReason = Literal["below_min_quantity", "below_min_value"]


@dataclass(frozen=True)
class LotChange:
    """One order the rule rounded (``sized > 0``) or skipped (``sized == 0``)."""

    client_id: str
    ticker: str
    side: str
    requested: float
    sized: float
    price: float
    #: Why the order was dropped, when a smallest order of the broker did it.
    reason: SkipReason | None = None

    @property
    def skipped(self) -> bool:
        return self.sized <= 0

    @property
    def notional(self) -> float:
        """Money value of what the rounding removed."""
        return abs(self.requested - self.sized) * self.price


@dataclass(frozen=True)
class LotResult:
    orders: list[Order]
    changes: list[LotChange] = field(default_factory=list)
    #: The orders as they came in, before rounding.
    requested: list[Order] = field(default_factory=list)

    @property
    def skipped(self) -> list[LotChange]:
        return [c for c in self.changes if c.skipped]

    def drift(self, equity: float) -> float:
        """Weight of the book lost to rounding and skips (a fraction)."""
        if not equity > 0:
            return 0.0
        return sum(c.notional for c in self.changes) / equity

    def summary(self) -> dict[str, list[str]]:
        """Tickers rounded and skipped, for a tick summary."""
        out: dict[str, list[str]] = {}
        skipped = sorted({c.ticker for c in self.changes if c.skipped})
        rounded = sorted({c.ticker for c in self.changes if not c.skipped})
        if skipped:
            out["lot_skipped"] = skipped
        if rounded:
            out["lot_rounded"] = rounded
        for c in self.changes:
            if c.reason is not None:
                out.setdefault(f"lot_{c.reason}", []).append(c.ticker)
        return out


@dataclass(frozen=True)
class LotRule:
    profile: LotProfile
    lot_sizes: Mapping[str, float] = field(default_factory=dict)
    #: A broker's answer per instrument; it wins over the profile.
    instruments: Mapping[str, InstrumentLot] = field(default_factory=dict)
    #: A broker asked for the tickers of the orders :meth:`size` sizes.
    source: LotSource | None = None

    @property
    def rounds(self) -> bool:
        return bool(self.profile.whole) or bool(self.instruments) or self.source is not None

    def with_instruments(self, specs: Mapping[str, InstrumentLot]) -> LotRule:
        """This rule with a broker's answers for some instruments."""
        return replace(self, instruments={**self.instruments, **specs})

    def spec(self, ticker: str, asset_class: str | None) -> InstrumentLot:
        """How ``ticker`` trades under this rule."""
        if is_option_id(ticker):
            return InstrumentLot(fractional=True)
        known = self.instruments.get(ticker)
        if known is not None:
            return known
        if (asset_class or "equity") not in self.profile.whole:
            return InstrumentLot(fractional=True)
        return InstrumentLot.whole(float(self.lot_sizes.get(ticker, 1.0)))

    def lot(self, ticker: str, asset_class: str | None) -> float | None:
        """The lot of ``ticker``; ``None`` when it trades in fractions."""
        spec = self.spec(ticker, asset_class)
        return None if spec.fractional else spec.step

    def quantity(
        self, ticker: str, asset_class: str | None, quantity: float, price: float | None
    ) -> float:
        """``quantity`` rounded down to what the broker takes; 0 when it is
        below the smallest order."""
        return self.fit(ticker, asset_class, quantity, price)[0]

    def fit(
        self, ticker: str, asset_class: str | None, quantity: float, price: float | None
    ) -> tuple[float, SkipReason | None]:
        """:meth:`quantity`, and which smallest order dropped it."""
        spec = self.spec(ticker, asset_class)
        sized = quantity
        # noise of the division, small enough that a coin never rounds up
        noise = _EPS if not spec.exact else 1e-12 * max(1.0, quantity / (spec.step or 1.0))
        if spec.step is not None:
            sized = round(math.floor(quantity / spec.step + noise) * spec.step, 12)
        smallest = spec.min_quantity
        if smallest is not None and sized < smallest - _EPS * min(1.0, smallest):
            return 0.0, "below_min_quantity"
        if sized <= 0:
            return 0.0, None
        if (
            spec.min_notional is not None
            and price is not None
            and math.isfinite(price)
            and sized * price < spec.min_notional - _EPS
        ):
            return 0.0, "below_min_value"
        return sized, None

    def size(
        self,
        orders: Sequence[Order],
        positions: Mapping[str, float],
        prices: Mapping[str, float],
        asset_classes: Mapping[str, str],
    ) -> LotResult:
        """``orders`` sized to lots against the book's ``positions``."""
        requested = list(orders)
        if not self.rounds:
            return LotResult(orders=requested, requested=requested)
        if self.source is not None:
            missing = sorted({o.ticker for o in requested} - set(self.instruments))
            answered = _ask(self.source, missing, self.lot_sizes) if missing else {}
            rule = replace(self, instruments={**self.instruments, **answered}, source=None)
            return rule.size(requested, positions, prices, asset_classes)
        out: list[Order] = []
        changes: list[LotChange] = []
        for order in requested:
            spec = self.spec(order.ticker, asset_classes.get(order.ticker))
            plain = spec.step is None and spec.min_quantity is None and spec.min_notional is None
            if plain or (not spec.exact and _closes_all(order, positions)):
                out.append(order)
                continue
            price = prices.get(order.ticker)
            sized, why = self.fit(
                order.ticker, asset_classes.get(order.ticker), order.quantity, price
            )
            if sized > 0 and abs(sized - order.quantity) <= _EPS * max(1.0, order.quantity):
                # float noise, not a fraction: snap it to the lot silently
                out.append(order if sized == order.quantity else replace(order, quantity=sized))
                continue
            changes.append(
                LotChange(
                    client_id=order.client_id,
                    ticker=order.ticker,
                    side=order.side,
                    requested=order.quantity,
                    sized=max(sized, 0.0),
                    price=float(price) if price is not None and math.isfinite(price) else 0.0,
                    reason=why,
                )
            )
            if sized > 0:
                out.append(replace(order, quantity=sized))
        return LotResult(orders=out, changes=changes, requested=requested)


def _closes_all(order: Order, positions: Mapping[str, float]) -> bool:
    held = positions.get(order.ticker, 0.0)
    if held == 0:
        return False
    closing = (order.side == "sell") == (held > 0)
    return closing and abs(order.quantity - abs(held)) <= _EPS * max(1.0, abs(held))


def _opens(order: Order, positions: Mapping[str, float]) -> bool:
    if order.position_effect is not None:
        return order.position_effect == "open"
    held = positions.get(order.ticker, 0.0)
    return held >= 0 if order.side == "buy" else held <= 0


@dataclass(frozen=True)
class LotReport:
    """What lot rounding did over one backtest (see the module doc)."""

    profile: str
    orders: int = 0
    rounded: int = 0
    skipped: int = 0
    skipped_notional: float = 0.0
    #: Mean and largest weight lost to rounding per decision with orders.
    mean_drift: float = 0.0
    max_drift: float = 0.0
    #: Book size at which the quantile of opening orders buys one lot.
    min_capital: float | None = None
    min_capital_profile: str = "whole_shares"

    @property
    def skipped_share(self) -> float:
        return self.skipped / self.orders if self.orders else 0.0

    def metrics(self) -> dict[str, float]:
        """Flat numbers for a survival report or an API view."""
        out = {
            "lot_orders": float(self.orders),
            "lot_rounded_orders": float(self.rounded),
            "lot_skipped_orders": float(self.skipped),
            "lot_skipped_share": self.skipped_share,
            "lot_skipped_notional": self.skipped_notional,
            "lot_mean_drift": self.mean_drift,
            "lot_max_drift": self.max_drift,
        }
        if self.min_capital is not None:
            out["min_capital"] = self.min_capital
        return out

    def to_dict(self) -> dict[str, object]:
        return {
            "profile": self.profile,
            "orders": self.orders,
            "rounded": self.rounded,
            "skipped": self.skipped,
            "skipped_share": self.skipped_share,
            "skipped_notional": self.skipped_notional,
            "mean_drift": self.mean_drift,
            "max_drift": self.max_drift,
            "min_capital": self.min_capital,
            "min_capital_profile": self.min_capital_profile,
        }


class LotStats:
    """Gathers lot results over a backtest's decisions."""

    def __init__(self, settings: LotSettings) -> None:
        self._settings = settings
        self._reference = settings.rule(settings.min_capital_profile)
        self._orders = self._rounded = self._skipped = 0
        self._skipped_notional = 0.0
        self._drifts: list[float] = []
        self._capital: list[float] = []

    def record(
        self,
        requested: Sequence[Order],
        result: LotResult,
        positions: Mapping[str, float],
        asset_classes: Mapping[str, str],
        equity: float,
    ) -> None:
        if not requested:
            return
        self._orders += len(requested)
        self._skipped += len(result.skipped)
        self._rounded += len(result.changes) - len(result.skipped)
        self._skipped_notional += sum(c.requested * c.price for c in result.skipped)
        self._drifts.append(result.drift(equity))
        if not equity > 0:
            return
        for order in requested:
            lot = self._reference.lot(order.ticker, asset_classes.get(order.ticker))
            if lot is None or not _opens(order, positions):
                continue
            self._capital.append(equity * lot / order.quantity)

    def report(self) -> LotReport:
        capital = None
        if self._capital:
            capital = float(np.quantile(self._capital, self._settings.min_capital_quantile))
        return LotReport(
            profile=self._settings.profile,
            orders=self._orders,
            rounded=self._rounded,
            skipped=self._skipped,
            skipped_notional=self._skipped_notional,
            mean_drift=float(np.mean(self._drifts)) if self._drifts else 0.0,
            max_drift=max(self._drifts, default=0.0),
            min_capital=capital,
            min_capital_profile=self._settings.min_capital_profile,
        )
