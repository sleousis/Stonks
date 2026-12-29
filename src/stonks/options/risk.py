"""Option risk analytics (roadmap 17.4): position and portfolio Greeks,
the max loss of a structure, and two margin estimates.

Positions are ``instrument -> signed quantity``: contracts for an option
(keyed by contract id) and shares for a stock. Money figures use the
contract multiplier.

Greeks
------
``dollar_delta`` is ``sum(delta x multiplier x qty x spot)`` plus shares x
spot. ``dollar_gamma`` is the change in dollar delta for a 1% move
(``gamma x multiplier x qty x spot^2 / 100``). ``vega`` is dollars per vol
point, ``theta`` dollars per calendar day.

Max loss
--------
The expiry payoff of a set of legs is piecewise linear in the underlying
price with kinks at the strikes, so its minimum sits at zero, at a strike,
or runs off to minus infinity when the slope above the last strike is
negative (a naked short call). ``max_loss`` is the worst payoff minus
what the legs are worth now, so a new structure's max loss includes the
premium paid, and a credit received offsets it.

Cover and expiry
----------------
A long option covers a short one of the same right only when it expires on
or after it: bought cover that expires first leaves the short leg naked.
``settlement_sets`` is the one place that pairs them. It splits the legs by
the day they settle and moves a spare long leg to the earlier short leg it
covers. Each set has its own worst case and the worst cases add up, since
two expiries can settle at different prices. A long leg that covers an
earlier short one is valued at intrinsic on that day, an approximation for
calendars.

Margin
------
- ``reg_t_requirement``: strategy-based, Reg T style. The requirement is
  the worst expiry value of the legs taken together (so a vertical needs
  its width, an iron condor its wider wing, a cash-secured put its strike,
  a covered call nothing beyond the shares). A leg set with unbounded loss
  (a naked short call) needs the naked formula: premium plus the larger
  of 20% of the underlying less the out-of-the-money amount and 10% of
  the underlying (15% and 10% for cash-settled index options).
- ``risk_based_requirement``: a simple portfolio-margin style estimate. It
  reprices the legs at underlying moves from -15% to +15% (index options
  -8% to +6%, as in the OCC's TIMS ranges) and takes the worst loss, with a
  floor of 0.375 x multiplier per short contract.

Stress grid
-----------
``stress_grid`` reprices a book under every pair of a spot move (plus and
minus 5, 10 and 20 percent) and a vol shift (plus and minus 10 points,
floored at 1 percent vol) and reports the profit against the book's value
now (REQ-ADV-OPTRISK-6). Research only: it changes nothing.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

from stonks.core.options import OptionContract, OptionRight, is_option_id, parse_contract_id
from stonks.options.market import PricingMarket, market_or_flat
from stonks.options.pricing import (
    ZERO_GREEKS,
    Greeks,
    PricingModel,
    default_model_for,
)

#: Equity and index scenario ranges of the risk-based estimate.
EQUITY_MOVES = tuple(m / 100 for m in range(-15, 16, 3))
INDEX_MOVES = (-0.08, -0.06, -0.04, -0.02, 0.0, 0.02, 0.04, 0.06)
#: Minimum per short contract (per share) of the risk-based estimate.
MIN_PER_SHORT_CONTRACT = 0.375
#: Spot moves and vol shifts (absolute, in vol) of the stress grid.
STRESS_SPOT_MOVES = (-0.20, -0.10, -0.05, 0.0, 0.05, 0.10, 0.20)
STRESS_VOL_SHIFTS = (-0.10, 0.0, 0.10)
#: The lowest vol a stressed option is priced at.
STRESS_MIN_VOL = 0.01


@dataclass(frozen=True)
class PortfolioGreeks:
    delta_shares: float = 0.0
    dollar_delta: float = 0.0
    dollar_gamma: float = 0.0
    vega: float = 0.0
    theta: float = 0.0

    def __add__(self, other: PortfolioGreeks) -> PortfolioGreeks:
        return PortfolioGreeks(
            delta_shares=self.delta_shares + other.delta_shares,
            dollar_delta=self.dollar_delta + other.dollar_delta,
            dollar_gamma=self.dollar_gamma + other.dollar_gamma,
            vega=self.vega + other.vega,
            theta=self.theta + other.theta,
        )


@dataclass(frozen=True)
class OptionRiskView:
    """What the option rules need to know about the market on one day.

    ``greeks`` and ``marks`` are per share of the underlying for each known
    contract; ``spots`` are underlying prices. A contract missing from
    ``greeks`` has unknown Greeks (no quote and no vol to price it)."""

    as_of: date
    contracts: Mapping[str, OptionContract] = field(default_factory=dict[str, OptionContract])
    greeks: Mapping[str, Greeks] = field(default_factory=dict[str, Greeks])
    marks: Mapping[str, float] = field(default_factory=dict[str, float])
    ivs: Mapping[str, float] = field(default_factory=dict[str, float])
    spots: Mapping[str, float] = field(default_factory=dict[str, float])
    rate: float = 0.0
    #: The book's position groups (instrument -> signed quantity each).
    groups: tuple[Mapping[str, float], ...] = ()
    #: Rates to each expiry and known dividends (roadmap 17.7). ``None``
    #: prices in a flat market of ``rate``.
    market: PricingMarket | None = None

    def pricing(self) -> PricingMarket:
        return market_or_flat(self.market, self.rate)

    def contract(self, instrument: str) -> OptionContract | None:
        known = self.contracts.get(instrument)
        if known is not None:
            return known
        return parse_contract_id(instrument) if is_option_id(instrument) else None

    def spot_of(self, contract: OptionContract) -> float | None:
        return self.spots.get(contract.underlying)


def position_greeks(
    instrument: str, quantity: float, view: OptionRiskView
) -> PortfolioGreeks | None:
    """Greeks of one position in money terms; ``None`` when unknown."""
    contract = view.contract(instrument)
    if contract is None:
        spot = view.spots.get(instrument)
        if spot is None:
            return None
        return PortfolioGreeks(delta_shares=quantity, dollar_delta=quantity * spot)
    greeks = view.greeks.get(contract.contract_id)
    spot = view.spot_of(contract)
    if greeks is None or spot is None:
        return None
    g = greeks.scaled(quantity * contract.multiplier)
    return PortfolioGreeks(
        delta_shares=g.delta,
        dollar_delta=g.delta * spot,
        dollar_gamma=g.gamma * spot * spot / 100.0,
        vega=g.vega_per_point,
        theta=g.theta_per_day,
    )


def portfolio_greeks(
    positions: Mapping[str, float], view: OptionRiskView
) -> tuple[PortfolioGreeks, list[str]]:
    """The book's Greeks and the instruments whose Greeks are unknown."""
    total = PortfolioGreeks()
    unknown: list[str] = []
    for instrument, qty in positions.items():
        if abs(qty) < 1e-12:
            continue
        g = position_greeks(instrument, qty, view)
        if g is None:
            unknown.append(instrument)
        else:
            total = total + g
    return total, sorted(unknown)


# ---- payoff and max loss --------------------------------------------------------


#: One option leg: the contract and its signed quantity.
OptionLeg = tuple[OptionContract, float]
_EPS = 1e-9


def _legs(
    positions: Mapping[str, float], view: OptionRiskView
) -> tuple[list[OptionLeg], dict[str, float]]:
    options: list[OptionLeg] = []
    shares: dict[str, float] = {}
    for instrument, qty in positions.items():
        contract = view.contract(instrument)
        if contract is None:
            shares[instrument] = shares.get(instrument, 0.0) + qty
        else:
            options.append((contract, qty))
    return options, shares


def _net_units(legs: Sequence[OptionLeg], right: OptionRight) -> float:
    """Long less short units (contracts times multiplier) of one right."""
    return sum(q * c.multiplier for c, q in legs if c.right == right)


def _take_longs(legs: list[OptionLeg], right: OptionRight, units: float) -> list[OptionLeg]:
    """Take ``units`` of long legs of ``right`` out of ``legs``."""
    taken: list[OptionLeg] = []
    for i, (contract, qty) in enumerate(legs):
        if contract.right != right or qty <= 0 or units <= _EPS:
            continue
        part = min(qty, units / contract.multiplier)
        units -= part * contract.multiplier
        taken.append((contract, part))
        legs[i] = (contract, qty - part)
    return taken


def settlement_sets(options: Iterable[OptionLeg]) -> list[list[OptionLeg]]:
    """One underlying's option legs by the day they settle, the latest day
    first (see Cover and expiry in the module doc)."""
    by_day: dict[date, list[OptionLeg]] = {}
    for contract, qty in options:
        if abs(qty) > _EPS:
            by_day.setdefault(contract.expiry, []).append((contract, qty))
    days = sorted(by_day, reverse=True)
    rights: tuple[OptionRight, ...] = ("call", "put")
    for i, day in enumerate(days):
        for right in rights:
            for later in days[:i]:
                units = min(-_net_units(by_day[day], right), _net_units(by_day[later], right))
                if units > _EPS:
                    by_day[day] += _take_longs(by_day[later], right, units)
    return [by_day[day] for day in days]


def _with_shares(
    options: Iterable[OptionLeg], shares: float
) -> Iterator[tuple[list[OptionLeg], float]]:
    """Each settlement set with the shares that stand behind it: what its
    short calls need, all of them when everything settles on one day. Sold
    short shares sit with the set that settles last."""
    sets = settlement_sets(options)
    if len(sets) <= 1:
        yield (sets[0] if sets else []), shares
        return
    left = shares
    for legs in sets:
        part = min(left, max(-_net_units(legs, "call"), 0.0))
        left -= part
        yield legs, part


def uncovered_shorts(
    options: Iterable[OptionLeg], right: OptionRight, shares: float = 0.0
) -> list[tuple[OptionContract, float]]:
    """The short legs of ``right`` that no long leg covers, with the units
    left open. ``shares`` cover calls too. Cover goes to the lowest call
    strike and the highest put strike first, the pairing that needs least."""
    open_legs: list[tuple[OptionContract, float]] = []
    for legs, held in _with_shares(options, shares):
        cover = sum(q * c.multiplier for c, q in legs if c.right == right and q > 0)
        if right == "call":
            cover += held
        shorts = [(c, -q * c.multiplier) for c, q in legs if c.right == right and q < 0]
        shorts.sort(key=lambda leg: leg[0].strike, reverse=right == "put")
        for contract, units in shorts:
            covered = min(max(cover, 0.0), units)
            cover -= covered
            if units - covered > _EPS:
                open_legs.append((contract, units - covered))
    return open_legs


def _settled_value(legs: Sequence[OptionLeg], shares: float, spot: float) -> float:
    return shares * spot + sum(q * c.multiplier * c.intrinsic(spot) for c, q in legs)


def expiry_value(positions: Mapping[str, float], view: OptionRiskView, spot: float) -> float:
    """What the legs are worth at expiry with the underlying at ``spot``
    (one underlying: shares of any ticker are valued at ``spot``)."""
    options, shares = _legs(positions, view)
    return _settled_value(options, sum(shares.values()), spot)


def _worst_settled(legs: Sequence[OptionLeg], shares: float) -> float:
    if shares + _net_units(legs, "call") < -1e-9:
        return -math.inf
    points = [0.0] + sorted({c.strike for c, _ in legs})
    return min(_settled_value(legs, shares, s) for s in points)


def worst_expiry_value(positions: Mapping[str, float], view: OptionRiskView) -> float:
    """The least the legs can be worth once they settle, over every
    underlying price, or ``-inf`` when it falls without bound. The worst
    cases of legs that settle on different days add up."""
    options, shares = _legs(positions, view)
    return sum(_worst_settled(legs, n) for legs, n in _with_shares(options, sum(shares.values())))


def current_value(positions: Mapping[str, float], view: OptionRiskView) -> float | None:
    """The legs marked now (``None`` when a mark or spot is missing)."""
    total = 0.0
    for instrument, qty in positions.items():
        contract = view.contract(instrument)
        if contract is None:
            spot = view.spots.get(instrument)
            if spot is None:
                return None
            total += qty * spot
        else:
            mark = view.marks.get(contract.contract_id)
            if mark is None:
                return None
            total += qty * mark * contract.multiplier
    return total


def max_loss(
    positions: Mapping[str, float], view: OptionRiskView, *, cost: float | None = None
) -> float:
    """The most the legs can lose from ``cost`` (what they cost to open;
    default: their current value). ``inf`` for unbounded loss."""
    worst = worst_expiry_value(positions, view)
    if math.isinf(worst):
        return math.inf
    basis = cost if cost is not None else current_value(positions, view)
    if basis is None:
        return math.inf
    return max(basis - worst, 0.0)


def book_max_loss(positions: Mapping[str, float], view: OptionRiskView) -> float:
    """The most the book's option positions can still lose from their marks,
    per underlying and settlement day, on top of holding its shares: shares
    behind a short call add nothing. ``inf`` when it has no bound or a mark
    is missing. A gain on one day never offsets a loss on another."""
    options, shares = _legs(positions, view)
    total = 0.0
    for underlying in sorted({c.underlying for c, _ in options}):
        left = max(shares.get(underlying, 0.0), 0.0)
        for legs in settlement_sets(leg for leg in options if leg[0].underlying == underlying):
            cover = min(left, max(-_net_units(legs, "call"), 0.0))
            left -= cover
            value = current_value({c.contract_id: q for c, q in legs}, view)
            if value is None:
                return math.inf
            total += max(value - _worst_settled(legs, cover), 0.0)
    return total


def is_unbounded(positions: Mapping[str, float], view: OptionRiskView) -> bool:
    return math.isinf(worst_expiry_value(positions, view))


# ---- margin ---------------------------------------------------------------------


def naked_requirement(contract: OptionContract, quantity: float, spot: float, mark: float) -> float:
    """Reg T requirement of ``quantity`` naked short contracts (a positive
    number of contracts sold)."""
    index = contract.settlement == "cash"
    base_pct = 0.15 if index else 0.20
    otm = max(contract.strike - spot, 0.0) if contract.is_call else max(spot - contract.strike, 0.0)
    floor = 0.10 * (spot if contract.is_call else contract.strike)
    per_share = mark + max(base_pct * spot - otm, floor)
    return per_share * contract.multiplier * abs(quantity)


def reg_t_requirement(positions: Mapping[str, float], view: OptionRiskView) -> float:
    """Strategy-based requirement of one group of legs (see the module doc).

    Short calls are covered by the group's shares and long calls first,
    lowest strike first (the pairing that needs the least); only what is
    left uncovered pays the naked formula."""
    worst = worst_expiry_value(positions, view)
    if not math.isinf(worst):
        return max(-worst, 0.0)
    options, shares = _legs(positions, view)
    bounded = {c.contract_id: q for c, q in options} | shares
    naked = 0.0
    for contract, units in uncovered_shorts(options, "call", sum(shares.values())):
        uncovered = units / contract.multiplier
        spot = view.spot_of(contract)
        if spot is None:
            return math.inf
        mark = view.marks.get(contract.contract_id, 0.0)
        naked += naked_requirement(contract, uncovered, spot, mark)
        bounded[contract.contract_id] += uncovered
    rest = worst_expiry_value(bounded, view)
    return max(-rest, 0.0) + naked


def _reprice(
    positions: Mapping[str, float],
    view: OptionRiskView,
    move: float,
    model: PricingModel | None,
    vol_shift: float = 0.0,
) -> float | None:
    total = 0.0
    market = view.pricing()
    for instrument, qty in positions.items():
        contract = view.contract(instrument)
        if contract is None:
            spot = view.spots.get(instrument)
            if spot is None:
                return None
            total += qty * spot * (1 + move)
            continue
        spot = view.spot_of(contract)
        iv = view.ivs.get(contract.contract_id)
        if spot is None:
            return None
        shocked = spot * (1 + move)
        if iv is None or contract.year_fraction(view.as_of) <= 0:
            price = contract.intrinsic(shocked)
        else:
            pricer = model or default_model_for(contract)
            vol = max(iv + vol_shift, STRESS_MIN_VOL) if vol_shift else iv
            price = pricer.price(market.inputs(contract, view.as_of, spot=shocked, vol=vol))
        total += qty * price * contract.multiplier
    return total


def risk_based_requirement(
    positions: Mapping[str, float],
    view: OptionRiskView,
    *,
    model: PricingModel | None = None,
) -> float:
    """Worst loss over the scenario moves (see the module doc)."""
    now = _reprice(positions, view, 0.0, model)
    if now is None:
        return math.inf
    options, _ = _legs(positions, view)
    index = any(c.settlement == "cash" for c, _ in options)
    moves = INDEX_MOVES if index else EQUITY_MOVES
    worst = 0.0
    for move in moves:
        value = _reprice(positions, view, move, model)
        if value is None:
            return math.inf
        worst = max(worst, now - value)
    floor = sum(MIN_PER_SHORT_CONTRACT * c.multiplier * -q for c, q in options if q < 0)
    return max(worst, floor)


@dataclass(frozen=True)
class StressGrid:
    """Profit of a book under each spot move (rows) and vol shift (columns)."""

    spot_moves: tuple[float, ...]
    vol_shifts: tuple[float, ...]
    #: ``rows[i][j]`` is the profit at ``spot_moves[i]`` and ``vol_shifts[j]``.
    rows: tuple[tuple[float, ...], ...]
    value_now: float

    def pnl(self, move: float, shift: float) -> float:
        return self.rows[self.spot_moves.index(move)][self.vol_shifts.index(shift)]

    @property
    def worst(self) -> float:
        return min(min(r) for r in self.rows)


def stress_grid(
    positions: Mapping[str, float],
    view: OptionRiskView,
    *,
    spot_moves: tuple[float, ...] = STRESS_SPOT_MOVES,
    vol_shifts: tuple[float, ...] = STRESS_VOL_SHIFTS,
    model: PricingModel | None = None,
) -> StressGrid | None:
    """The book repriced on the grid (see the module doc), or ``None`` when
    a spot is unknown. An option with no known vol moves with its intrinsic
    value only."""
    now = _reprice(positions, view, 0.0, model)
    if now is None:
        return None
    rows: list[tuple[float, ...]] = []
    for move in spot_moves:
        row: list[float] = []
        for shift in vol_shifts:
            value = _reprice(positions, view, move, model, shift)
            if value is None:  # pragma: no cover - same spots as ``now``
                return None
            row.append(value - now)
        rows.append(tuple(row))
    return StressGrid(tuple(spot_moves), tuple(vol_shifts), tuple(rows), now)


def group_positions(
    positions: Mapping[str, float], groups: Iterable[Mapping[str, float]]
) -> list[dict[str, float]]:
    """Split a book into the given groups plus one group per remaining
    position (quantities a group claims are taken from the book first)."""
    left = {k: v for k, v in positions.items() if abs(v) > 1e-12}
    out: list[dict[str, float]] = []
    for group in groups:
        claimed: dict[str, float] = {}
        for instrument, qty in group.items():
            held = left.get(instrument, 0.0)
            if held * qty <= 0:
                continue
            take = qty if abs(held) >= abs(qty) else held
            claimed[instrument] = take
            left[instrument] = held - take
        if claimed:
            out.append(claimed)
    out.extend({k: v} for k, v in left.items() if abs(v) > 1e-12)
    return out


def book_requirement(
    positions: Mapping[str, float],
    view: OptionRiskView,
    groups: Iterable[Mapping[str, float]] = (),
    *,
    method: str = "reg_t",
) -> float:
    """Margin requirement of a book: the sum over its groups. Shares alone
    need nothing here (they are paid in cash)."""
    total = 0.0
    for group in group_positions(positions, groups):
        if not any(view.contract(k) is not None for k in group):
            continue
        if method == "risk_based":
            total += risk_based_requirement(group, view)
        else:
            total += reg_t_requirement(group, view)
    return total


ZERO = PortfolioGreeks()
__all__ = [
    "ZERO",
    "ZERO_GREEKS",
    "OptionRiskView",
    "PortfolioGreeks",
    "book_max_loss",
    "book_requirement",
    "current_value",
    "expiry_value",
    "group_positions",
    "is_unbounded",
    "max_loss",
    "naked_requirement",
    "portfolio_greeks",
    "position_greeks",
    "reg_t_requirement",
    "risk_based_requirement",
    "settlement_sets",
    "uncovered_shorts",
    "worst_expiry_value",
]
