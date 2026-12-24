"""Realized gains per lot (roadmap 20.5). Pure: fills in, disposals out.

Rules, per ticker in fill order:

- A buy first covers open short lots (oldest first), then opens a long lot
  whose cost is its price plus its fee.
- A sell closes long lots: with ``lot_method = "specific"`` the lots the
  person picked for that sell first, then the oldest (FIFO). What is left
  opens a short lot whose proceeds are the price less the fee.
- A cover realizes the short: acquired is the short sale's day, disposed is
  the cover's day, and it is always short term.
- Holding period: long when held more than one year, else short.
- US wash sales (``wash_sales`` on, jurisdiction ``us``): a long lot sold
  at a loss with a buy of the same ticker within 30 days before or after
  (other than the lots it sold) has its loss disallowed pro rata by the
  replacement quantity. The disallowed amount is added to the replacement
  buy's cost, spread over that buy's shares. Short covers are not
  adjusted, and the holding period of the replaced lot is not carried over.
- An option that was assigned or exercised is not a gain of its own
  (REQ-ADV-OPTLIVE-19): the premium moves into the shares it delivered.
  What a long call cost is added to the shares bought and what a short put
  brought in is taken off. What a long put cost comes off the proceeds of
  the shares sold and what a short call brought in is added.
- EU and Cyprus: no wash sale adjustment.
- UK: no lots. The regime names share matching (same day, 30 days, section
  104 holding), which :mod:`stonks.tax.uk_shares` does. ``lot_method`` and
  the picks have no effect there.
- A fill with ``cost_known`` off (shares a holdings export says were held
  that no trade explains) opens a lot whose cost is unknown. A sale of it
  is a disposal with no cost and no gain, never a wash sale, and every
  amount that needs the cost stays empty: nothing is guessed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Literal

from stonks.core.give_way import give_way
from stonks.core.jurisdictions import Jurisdiction
from stonks.tax.regimes import Domicile, regime

LotMethod = Literal["fifo", "specific"]
HoldingPeriod = Literal["short", "long"]
LotKind = Literal["long", "short"]
#: How a sale found its cost: one lot (FIFO or picked), or a UK share
#: matching rule (:mod:`stonks.tax.uk_shares`).
Matching = Literal["lot", "same_day", "thirty_days", "section_104", "later_buy"]
#: ``(amount, currency, day) -> amount in the base currency``, or ``None``
#: when no rate converts it.
Convert = Callable[[float, str | None, date], float | None]

WASH_WINDOW = timedelta(days=30)
_EPS = 1e-9


@dataclass(frozen=True)
class TaxFill:
    id: int
    ticker: str
    side: Literal["buy", "sell"]
    quantity: float
    price: float
    fee: float
    filled_at: datetime
    currency: str | None = None
    #: Set on the fill that took an assigned or exercised option off the
    #: book: the id of the stock fill it settled into. The option's premium
    #: goes into that fill's price instead of being a gain.
    settles_into: int | None = None
    #: False for shares whose price paid is unknown (an opening holding
    #: from a holdings export): ``price`` is then not a cost.
    cost_known: bool = True

    @property
    def day(self) -> date:
        return self.filled_at.date()


@dataclass(frozen=True)
class TaxSplit:
    """A split of ``ratio`` new shares per old share from ``ex_date`` on."""

    ticker: str
    ex_date: date
    ratio: float


@dataclass(frozen=True)
class TaxSettings:
    jurisdiction: Jurisdiction = "us"
    lot_method: LotMethod = "fifo"
    wash_sales: bool = True
    #: Cyprus only: whether the owner is domiciled for the Special Defence
    #: Contribution on dividends (REQ-BOOKS-TAX-26).
    domicile: Domicile = "non_domiciled"

    @property
    def applies_wash_sales(self) -> bool:
        return self.jurisdiction == "us" and self.wash_sales

    @property
    def matches_shares(self) -> bool:
        """The jurisdiction matches shares by rule instead of closing lots."""
        return regime(self.jurisdiction).lot_matching == "uk_shares"


@dataclass(frozen=True)
class CostPart:
    """What the shares bought on ``day`` put into a cost."""

    day: date
    currency: str | None
    amount: float
    #: False when the shares' price paid is unknown.
    known: bool = True


def _parts_in_base(parts: Sequence[CostPart], convert: Convert) -> float | None:
    """The parts converted at the rate of each purchase day, or ``None``
    when one has no rate or an unknown cost."""
    total = 0.0
    for p in parts:
        if not p.known:
            return None
        amount = convert(p.amount, p.currency, p.day)
        if amount is None:
            return None
        total += amount
    return total


@dataclass(frozen=True)
class Disposal:
    ticker: str
    kind: LotKind
    quantity: float
    acquired: date
    disposed: date
    proceeds: float
    cost_basis: float
    wash_sale_disallowed: float
    currency: str | None
    #: The fill that opened the lot and the fill that closed it.
    open_fill_id: int
    close_fill_id: int
    matching: Matching = "lot"
    #: The cost by purchase day, when several days make it up (UK shares).
    cost_parts: tuple[CostPart, ...] = ()
    #: False when part of the cost is unknown: ``cost_basis`` and ``gain``
    #: then mean nothing and every reader leaves them out.
    cost_known: bool = True

    @property
    def gain(self) -> float:
        """Proceeds less cost, with the disallowed wash sale loss added back."""
        return self.proceeds - self.cost_basis + self.wash_sale_disallowed

    @property
    def holding_period(self) -> HoldingPeriod:
        # UK share matching has no holding period: one rate, counted as short.
        if self.kind == "short" or self.matching != "lot":
            return "short"
        return "long" if self.disposed > _one_year_after(self.acquired) else "short"

    @property
    def sale_day(self) -> date:
        """When the proceeds came in: the sale, which opens a short."""
        return self.acquired if self.kind == "short" else self.disposed

    @property
    def purchase_day(self) -> date:
        """When the cost was paid: the buy, which covers a short."""
        return self.disposed if self.kind == "short" else self.acquired

    @property
    def mixed_currencies(self) -> bool:
        """Part of the cost was paid in another currency than the sale, so
        cost and gain only mean something in the base currency."""
        return any(p.currency != self.currency for p in self.cost_parts)

    def cost_in_base(self, convert: Convert) -> float | None:
        """The cost at the rate of each purchase day, ``None`` when unknown."""
        if not self.cost_known:
            return None
        if self.cost_parts:
            return _parts_in_base(self.cost_parts, convert)
        return convert(self.cost_basis, self.currency, self.purchase_day)


@dataclass(frozen=True)
class OpenLot:
    """A lot still held. For a long lot the basis is what it cost (fee and
    wash sale basis included); for a short lot it is what the short sale
    brought in, less its fee."""

    ticker: str
    kind: LotKind
    quantity: float
    acquired: date
    #: Cost per share (long) or proceeds per share (short), before any wash
    #: sale basis.
    per_share: float
    #: Disallowed wash sale loss added to this lot's basis.
    wash_sale_adjustment: float
    currency: str | None
    open_fill_id: int
    matching: Matching = "lot"
    #: The cost by purchase day (a UK section 104 holding).
    cost_parts: tuple[CostPart, ...] = ()
    #: False when part of the basis is unknown (see :class:`Disposal`).
    cost_known: bool = True

    @property
    def mixed_currencies(self) -> bool:
        return any(p.currency != self.currency for p in self.cost_parts)

    def cost_in_base(self, convert: Convert) -> float | None:
        """The basis at the rate of each purchase day (for a short, the
        day its proceeds came in), ``None`` when unknown."""
        if not self.cost_known:
            return None
        if self.cost_parts:
            return _parts_in_base(self.cost_parts, convert)
        return convert(self.cost_basis, self.currency, self.acquired)

    @property
    def cost_basis(self) -> float:
        return self.per_share * self.quantity + self.wash_sale_adjustment

    def days_held(self, as_of: date) -> int:
        return max(0, (as_of - self.acquired).days)

    def long_term_on(self) -> date | None:
        """The first day a sale would be long term; ``None`` for a short and
        for a pooled holding, which has no holding period."""
        if self.kind == "short" or self.matching != "lot":
            return None
        return _one_year_after(self.acquired) + timedelta(days=1)

    def holding_period(self, as_of: date) -> HoldingPeriod:
        starts = self.long_term_on()
        return "long" if starts is not None and as_of >= starts else "short"


def _one_year_after(day: date) -> date:
    try:
        return day.replace(year=day.year + 1)
    except ValueError:  # 29 February
        return day.replace(year=day.year + 1, day=28)


@dataclass
class _Lot:
    fill_id: int
    kind: LotKind
    day: date
    quantity: float
    #: Cost per share for a long lot, proceeds per share for a short lot.
    per_share: float
    currency: str | None
    #: Wash sale basis added to this lot, not yet consumed by a sale.
    added_basis: float = 0.0
    cost_known: bool = True


@dataclass
class _Book:
    lots: list[_Lot] = field(default_factory=list)


def realized_disposals(
    fills: Iterable[TaxFill],
    settings: TaxSettings | None = None,
    picks: Mapping[int, Sequence[tuple[int, float]]] | None = None,
    splits: Iterable[TaxSplit] = (),
) -> list[Disposal]:
    """Every realized disposal of ``fills``, in fill order.

    ``picks`` maps a sell fill id to ``(buy fill id, quantity)`` pairs it
    closes first (``lot_method = "specific"`` only). ``splits`` rescale the
    open lots of their ticker (quantity x ratio, per share / ratio) before
    the first fill on or after the ex-date, so fills keep their own share
    count."""
    if (settings or TaxSettings()).matches_shares:
        from stonks.tax.uk_shares import match_shares

        return match_shares(fills, splits)[0]
    return _replay(fills, settings, picks, splits)[0]


def open_lots(
    fills: Iterable[TaxFill],
    as_of: date,
    settings: TaxSettings | None = None,
    picks: Mapping[int, Sequence[tuple[int, float]]] | None = None,
    splits: Iterable[TaxSplit] = (),
) -> list[OpenLot]:
    """The lots still open at the end of ``as_of``, by ticker then age.

    The same replay as :func:`realized_disposals` over the fills filled on
    or before ``as_of``, so a lot's cost carries its fee and any wash sale
    basis moved onto it. Splits with an ex-date on or before ``as_of``
    rescale the lots even when no later fill of the ticker came."""
    upto = [f for f in fills if f.day <= as_of]
    if (settings or TaxSettings()).matches_shares:
        from stonks.tax.uk_shares import match_shares

        return match_shares(upto, [s for s in splits if s.ex_date <= as_of])[1]
    books = _replay(upto, settings, picks, splits, until=as_of)[1]
    out: list[OpenLot] = []
    for ticker in sorted(books):
        for lot in books[ticker].lots:
            if lot.quantity <= _EPS:
                continue
            out.append(
                OpenLot(
                    ticker=ticker,
                    kind=lot.kind,
                    quantity=lot.quantity,
                    acquired=lot.day,
                    per_share=lot.per_share,
                    wash_sale_adjustment=lot.added_basis,
                    currency=lot.currency,
                    open_fill_id=lot.fill_id,
                    cost_known=lot.cost_known,
                )
            )
    return out


def _replay(
    fills: Iterable[TaxFill],
    settings: TaxSettings | None = None,
    picks: Mapping[int, Sequence[tuple[int, float]]] | None = None,
    splits: Iterable[TaxSplit] = (),
    *,
    until: date | None = None,
) -> tuple[list[Disposal], dict[str, _Book]]:
    """Disposals in fill order and the open lots left per ticker. With
    ``until``, splits due on or before it that no fill reached yet are
    applied to the open lots at the end."""
    cfg = settings or TaxSettings()
    # an option leaves the book before the shares it settles into arrive
    ordered = sorted(fills, key=lambda f: (f.filled_at, f.settles_into is None, f.id))
    #: Net premium paid (received: negative) for the options that settled
    #: into each stock fill.
    premium: dict[int, float] = {}
    specific = picks if cfg.lot_method == "specific" and picks else {}
    books: dict[str, _Book] = {}
    out: list[Disposal] = []
    #: Wash sale basis waiting for a buy that has not happened yet.
    pending_basis: dict[int, float] = {}
    #: Replacement shares already used per buy fill.
    used_as_replacement: dict[int, float] = {}
    buys_by_ticker: dict[str, list[TaxFill]] = {}
    for f in ordered:
        if f.side == "buy":
            buys_by_ticker.setdefault(f.ticker, []).append(f)

    due_splits: dict[str, list[TaxSplit]] = {}
    for sp in sorted(splits, key=lambda x: x.ex_date):
        if sp.ratio > 0:
            due_splits.setdefault(sp.ticker, []).append(sp)

    for f in ordered:
        give_way()
        book = books.setdefault(f.ticker, _Book())
        waiting = due_splits.get(f.ticker)
        while waiting and waiting[0].ex_date <= f.day:
            ratio = waiting.pop(0).ratio
            for lot in book.lots:
                lot.quantity *= ratio
                lot.per_share /= ratio
        if f.settles_into is not None:
            paid = _settle(book, f, specific.get(f.id, ()))
            premium[f.settles_into] = premium.get(f.settles_into, 0.0) + paid
            continue
        paid = premium.pop(f.id, 0.0)
        if paid and f.quantity:
            per_share = paid / f.quantity
            f = replace(f, price=f.price + (per_share if f.side == "buy" else -per_share))
        if f.side == "buy":
            remaining = f.quantity
            fee_per_share = f.fee / f.quantity if f.quantity else 0.0
            for lot in [x for x in book.lots if x.kind == "short"]:
                if remaining <= _EPS:
                    break
                qty = min(lot.quantity, remaining)
                out.append(
                    Disposal(
                        ticker=f.ticker,
                        kind="short",
                        quantity=qty,
                        acquired=lot.day,
                        disposed=f.day,
                        proceeds=lot.per_share * qty,
                        cost_basis=(f.price + fee_per_share) * qty,
                        wash_sale_disallowed=0.0,
                        currency=f.currency or lot.currency,
                        open_fill_id=lot.fill_id,
                        close_fill_id=f.id,
                        cost_known=f.cost_known and lot.cost_known,
                    )
                )
                lot.quantity -= qty
                remaining -= qty
            book.lots = [x for x in book.lots if x.quantity > _EPS]
            if remaining > _EPS:
                added = pending_basis.pop(f.id, 0.0) * (remaining / f.quantity)
                book.lots.append(
                    _Lot(
                        f.id,
                        "long",
                        f.day,
                        remaining,
                        f.price + fee_per_share,
                        f.currency,
                        added,
                        cost_known=f.cost_known,
                    )
                )
            continue

        # a sell
        remaining = f.quantity
        fee_per_share = f.fee / f.quantity if f.quantity else 0.0
        net_price = f.price - fee_per_share
        chosen: list[tuple[_Lot, float]] = []
        longs = [x for x in book.lots if x.kind == "long"]
        for buy_id, qty in specific.get(f.id, ()):
            lot = next((x for x in longs if x.fill_id == buy_id), None)
            if lot is None or remaining <= _EPS:
                continue
            take = min(qty, lot.quantity - _taken(chosen, lot), remaining)
            if take > _EPS:
                chosen.append((lot, take))
                remaining -= take
        for lot in longs:
            if remaining <= _EPS:
                break
            take = min(lot.quantity - _taken(chosen, lot), remaining)
            if take > _EPS:
                chosen.append((lot, take))
                remaining -= take
        sold_lots = {lot.fill_id for lot, _ in chosen}
        for lot, qty in chosen:
            added = lot.added_basis * (qty / lot.quantity) if lot.quantity > _EPS else 0.0
            lot.added_basis -= added
            cost = lot.per_share * qty + added
            proceeds = net_price * qty
            disallowed = 0.0
            loss = cost - proceeds
            known = lot.cost_known and f.cost_known
            if known and loss > _EPS and cfg.applies_wash_sales:
                disallowed = _wash(
                    f,
                    qty,
                    loss,
                    buys_by_ticker.get(f.ticker, []),
                    sold_lots,
                    used_as_replacement,
                    book,
                    pending_basis,
                )
            out.append(
                Disposal(
                    ticker=f.ticker,
                    kind="long",
                    quantity=qty,
                    acquired=lot.day,
                    disposed=f.day,
                    proceeds=proceeds,
                    cost_basis=cost,
                    wash_sale_disallowed=disallowed,
                    currency=f.currency or lot.currency,
                    open_fill_id=lot.fill_id,
                    close_fill_id=f.id,
                    cost_known=known,
                )
            )
            lot.quantity -= qty
        book.lots = [x for x in book.lots if x.quantity > _EPS]
        if remaining > _EPS:
            book.lots.append(
                _Lot(
                    f.id, "short", f.day, remaining, net_price, f.currency, cost_known=f.cost_known
                )
            )
    if until is not None:
        for ticker, waiting in due_splits.items():
            book = books.get(ticker)
            while book is not None and waiting and waiting[0].ex_date <= until:
                ratio = waiting.pop(0).ratio
                for lot in book.lots:
                    lot.quantity *= ratio
                    lot.per_share /= ratio
    return out, books


def _settle(book: _Book, f: TaxFill, picked: Sequence[tuple[int, float]]) -> float:
    """Take an assigned or exercised option off the book and return the net
    premium paid for it, fees included (negative: received). Contracts the
    book never opened carry no premium and open no lot."""
    kind: LotKind = "long" if f.side == "sell" else "short"
    held = [x for x in book.lots if x.kind == kind]
    first = [(x, qty) for lot_id, qty in picked for x in held if x.fill_id == lot_id]
    remaining = f.quantity
    paid = f.fee
    for lot, limit in [*first, *((x, x.quantity) for x in held)]:
        qty = min(lot.quantity, limit, remaining)
        if qty <= _EPS:
            continue
        added = lot.added_basis * (qty / lot.quantity)
        lot.added_basis -= added
        paid += (lot.per_share * qty if kind == "long" else -lot.per_share * qty) + added
        lot.quantity -= qty
        remaining -= qty
    book.lots = [x for x in book.lots if x.quantity > _EPS]
    return paid


def _taken(chosen: list[tuple[_Lot, float]], lot: _Lot) -> float:
    return sum(q for x, q in chosen if x is lot)


def _wash(
    sale: TaxFill,
    quantity: float,
    loss: float,
    buys: Sequence[TaxFill],
    sold_lots: set[int],
    used: dict[int, float],
    book: _Book,
    pending: dict[int, float],
) -> float:
    """Disallow ``loss`` on ``quantity`` sold shares pro rata by the
    replacement shares bought within 30 days before or after the sale, and
    move each part to its replacement buy's basis. Returns the disallowed
    amount."""
    need = quantity
    disallowed = 0.0
    for buy in buys:
        if need <= _EPS:
            break
        if buy.id in sold_lots or buy.id == sale.id:
            continue
        # an opening holding was held before, its day is no purchase
        if not buy.cost_known:
            continue
        if abs((buy.day - sale.day).days) > WASH_WINDOW.days:
            continue
        if buy.filled_at == sale.filled_at and buy.id < sale.id:
            continue
        lot = next((x for x in book.lots if x.fill_id == buy.id and x.kind == "long"), None)
        later = buy.filled_at > sale.filled_at
        if lot is None and not later:
            # bought before and already sold: nothing is held to replace
            continue
        free = buy.quantity - used.get(buy.id, 0.0)
        if lot is not None and not later:
            free = min(free, lot.quantity)
        take = min(free, need)
        if take <= _EPS:
            continue
        part = loss * (take / quantity)
        used[buy.id] = used.get(buy.id, 0.0) + take
        need -= take
        disallowed += part
        if lot is not None:
            lot.added_basis += part
        else:
            pending[buy.id] = pending.get(buy.id, 0.0) + part
    return disallowed
