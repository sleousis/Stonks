"""The execution quality report (REQ-EXEC-TCA-3): how well each kind of
order was filled.

One :class:`QualityGroup` per order kind (an algo by its name, see
:mod:`stonks.production.order_kinds`) over the orders given, which the
service picks: one portfolio, one month, real money apart from paper.

- **Fill rate**: the filled part of what was ordered, by value at the
  decision price, over the orders that are done. An order still working and
  one the broker refused are counted apart.
- **Price improvement** of a filled order, positive when it beat the
  market it met: against the far side of the live quote held when the order
  was sent (the ask for a buy, the bid for a sell), else against the arrival
  price. ``against_quote`` says how many had a quote.
- **Cost against the model**: the shortfall and the cost model's estimate
  over the orders that recorded one, and their difference.

Every figure weighs an order by its value times ``weights[client_id]``, the
rate into one currency. An order with no weight is left out by the caller.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from stonks.production.order_kinds import ORDER_KINDS, OrderKind
from stonks.production.tca import OrderTca

_BPS = 10_000.0
_WORKING = frozenset({"pending", "partially_filled"})
#: A difference below this share of the price is the same price.
_SAME = 1e-9


@dataclass(frozen=True)
class Improvement:
    """How much better than the market it met one order was filled."""

    #: Per share, positive: better than the reference.
    per_share: float
    reference: float
    against_quote: bool


@dataclass(frozen=True)
class QualityGroup:
    #: ``limit_on_open``, ``algo:adaptive``, ...
    key: str
    kind: OrderKind
    algo: str | None
    orders: int
    filled: int
    part_filled: int
    unfilled: int
    working: int
    rejected: int
    fill_rate: float | None
    improvement_bps: float | None
    improved: int
    worse: int
    #: Orders with an improvement figure, and those measured on a quote.
    measured: int
    against_quote: int
    is_bps: float | None
    expected_bps: float | None
    model_gap_bps: float | None


def price_improvement(row: OrderTca) -> Improvement | None:
    """``row``'s fill against the market it met, ``None`` while unknown."""
    s = row.shortfall
    if s.fill_price is None:
        return None
    buy = s.side == "buy"
    quote = row.arrival_ask if buy else row.arrival_bid
    reference = quote if quote is not None else s.arrival_price
    if reference is None or reference <= 0:
        return None
    better = reference - s.fill_price if buy else s.fill_price - reference
    return Improvement(better, reference, quote is not None)


def quality_groups(rows: Iterable[OrderTca], weights: Mapping[str, float]) -> list[QualityGroup]:
    """One group per order kind that has orders, in the order of
    ``ORDER_KINDS``, algos by name."""
    groups: dict[str, list[OrderTca]] = {}
    for row in rows:
        if row.client_id in weights:
            groups.setdefault(row.kind_key, []).append(row)
    ordered = sorted(groups.items(), key=lambda g: (ORDER_KINDS.index(g[1][0].kind), g[0]))
    return [_group(key, members, weights) for key, members in ordered]


def _group(key: str, rows: Sequence[OrderTca], weights: Mapping[str, float]) -> QualityGroup:
    filled = part = unfilled = working = rejected = 0
    ordered_value = filled_value = 0.0
    gain = gain_value = 0.0
    improved = worse = measured = against_quote = 0
    cost = estimate = cost_value = 0.0
    for row in rows:
        s, w = row.shortfall, weights[row.client_id]
        if row.status in _WORKING:
            working += 1
        elif row.status == "rejected" and s.filled_quantity <= 0:
            rejected += 1
        else:
            ordered_value += s.decision_notional * w
            filled_value += min(s.filled_notional, s.decision_notional) * w
            if s.filled_quantity <= 0:
                unfilled += 1
            elif s.unfilled_quantity > 1e-9:
                part += 1
            else:
                filled += 1
        got = price_improvement(row)
        if got is not None:
            measured += 1
            against_quote += got.against_quote
            gain += got.per_share * s.filled_quantity * w
            gain_value += got.reference * s.filled_quantity * w
            if abs(got.per_share) > got.reference * _SAME:
                improved += got.per_share > 0
                worse += got.per_share < 0
        if s.is_cost is not None and s.expected_bps is not None:
            cost += s.is_cost * w
            estimate += s.expected_bps / _BPS * s.filled_notional * w
            cost_value += s.filled_notional * w
    is_bps = cost / cost_value * _BPS if cost_value > 0 else None
    expected = estimate / cost_value * _BPS if cost_value > 0 else None
    return QualityGroup(
        key=key,
        kind=rows[0].kind,
        algo=rows[0].algo if rows[0].kind == "algo" else None,
        orders=len(rows),
        filled=filled,
        part_filled=part,
        unfilled=unfilled,
        working=working,
        rejected=rejected,
        fill_rate=filled_value / ordered_value if ordered_value > 0 else None,
        improvement_bps=gain / gain_value * _BPS if gain_value > 0 else None,
        improved=improved,
        worse=worse,
        measured=measured,
        against_quote=against_quote,
        is_bps=is_bps,
        expected_bps=expected,
        model_gap_bps=is_bps - expected if is_bps is not None and expected is not None else None,
    )
