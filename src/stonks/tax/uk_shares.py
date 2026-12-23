"""UK share matching (REQ-BOOKS-TAX-21). Pure: fills in, disposals and the
shares still held out. Not tax advice.

HMRC treats shares of one class as one thing: no lot is picked. A sale is
matched, in this order (CG51560, HS284):

1. **Same day**: the buys of that day. All of a day's buys count as one
   buy, all of its sales as one sale.
2. **30 days**: the buys of the 30 days after the sale, earliest first
   (the "bed and breakfast" rule). Earlier sales are matched first.
3. **Section 104 holding**: the pool of every other share, at its average
   cost.
4. A sale of more than all of these (a short sale) is matched with the next
   later buys, earliest first. Until they come it is an open short.

A sale is a disposal of the day it was made, also when a later buy supplies
its cost. A split rescales every share count, so shares bought after a split
match shares sold before it. The pool keeps what each purchase day put in,
in its own currency, so its cost converts to the base currency at the rate
of each purchase day. A partial sale takes the same fraction of every entry,
which is the average cost.

An option that was assigned or exercised is no disposal of its own: its
premium moves into the price of the shares it delivered, before those shares
are matched (REQ-ADV-OPTLIVE-19).

Shares whose price paid is unknown (an opening holding from a holdings
export) enter the pool with an unknown cost, and so does every sale that
draws on them: their cost and gain stay empty, never guessed. Their day is
the day Stonks first knows of them, not a purchase, so the same day and 30
day rules never match them.

Only the fills given count. A report as of a day does not know the buys of
the next 30 days, so a later report can move cost between a sale and the
pool.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from stonks.tax.lots import CostPart, Disposal, Matching, OpenLot, TaxFill, TaxSplit

__all__ = ["MATCH_WINDOW", "match_shares"]

#: A buy this long after a sale, at most, supplies its cost (TCGA92/S106A).
MATCH_WINDOW = timedelta(days=30)
_EPS = 1e-9
_RULES: tuple[Matching, ...] = ("same_day", "thirty_days", "section_104", "later_buy")


@dataclass
class _Side:
    """One day's buys, or its sales, of one ticker in one currency."""

    side: str
    day: date
    currency: str | None
    #: The last fill of the group.
    fill_id: int = 0
    #: Share counts are in today's shares (every split applied).
    quantity: float = 0.0
    #: The cost of the buys with fees, or the sale proceeds less fees.
    money: float = 0.0
    #: Shares no match has used yet.
    left: float = 0.0
    #: The stock fill these assigned or exercised contracts became.
    settles_into: int | None = None
    #: False for buys whose price paid is unknown.
    known: bool = True

    @property
    def per_share(self) -> float:
        return self.money / self.quantity


@dataclass
class _Pool:
    quantity: float = 0.0
    parts: list[CostPart] = field(default_factory=list)
    first_fill_id: int = 0

    def add(self, buy: _Side) -> None:
        if not self.parts:
            self.first_fill_id = buy.fill_id
        self.quantity += buy.left
        self.parts.append(CostPart(buy.day, buy.currency, buy.per_share * buy.left, buy.known))
        buy.left = 0.0

    def take(self, quantity: float) -> tuple[CostPart, ...]:
        """Remove ``quantity`` at the average cost: the same fraction of
        every entry."""
        share = quantity / self.quantity
        taken = tuple(CostPart(p.day, p.currency, p.amount * share, p.known) for p in self.parts)
        self.quantity -= quantity
        if self.quantity <= _EPS:
            self.quantity, self.parts = 0.0, []
        else:
            self.parts = [
                CostPart(p.day, p.currency, p.amount - t.amount, p.known)
                for p, t in zip(self.parts, taken, strict=True)
            ]
        return taken


def match_shares(
    fills: Iterable[TaxFill], splits: Iterable[TaxSplit] = ()
) -> tuple[list[Disposal], list[OpenLot]]:
    """Every matched sale by day, and what is still held: one pool per
    ticker, or one open short per sale no buy has matched yet."""
    by_ticker: dict[str, list[TaxFill]] = {}
    for f in sorted(fills, key=lambda x: (x.filled_at, x.id)):
        if f.quantity > _EPS:
            by_ticker.setdefault(f.ticker, []).append(f)
    split_list = [s for s in splits if s.ratio > 0]
    disposals: list[Disposal] = []
    held: list[OpenLot] = []
    #: Net premium paid (received: negative) for the options that settled
    #: into each stock fill.
    premium: dict[int, float] = {}
    # options that became shares first: their premium prices those shares
    settling = {t for t, own in by_ticker.items() if any(f.settles_into is not None for f in own)}
    for ticker in sorted(by_ticker, key=lambda t: (t not in settling, t)):
        own = [s for s in split_list if s.ticker == ticker]
        mine = [_with_premium(f, premium.get(f.id, 0.0)) for f in by_ticker[ticker]]
        got, open_now = _match_ticker(ticker, mine, own)
        into = {f.id: f.settles_into for f in mine if f.settles_into is not None}
        for d in got:
            # a settled buy supplied the cost, or a settled sale took it out
            stock = into.get(d.close_fill_id, into.get(d.open_fill_id))
            if stock is None:
                disposals.append(d)
            else:
                premium[stock] = premium.get(stock, 0.0) + d.cost_basis - d.proceeds
        held.extend(open_now)
    held.sort(key=lambda lot: lot.ticker)
    disposals.sort(key=lambda d: (d.disposed, d.close_fill_id, _RULES.index(d.matching)))
    return disposals, held


def _with_premium(f: TaxFill, paid: float) -> TaxFill:
    """``f`` with the premium ``paid`` in its price: more cost for a buy,
    less proceeds for a sale."""
    if not paid:
        return f
    per_share = paid / f.quantity
    return replace(f, price=f.price + (per_share if f.side == "buy" else -per_share))


def _match_ticker(
    ticker: str, fills: Sequence[TaxFill], splits: Sequence[TaxSplit]
) -> tuple[list[Disposal], list[OpenLot]]:
    def factor(day: date) -> float:
        """Today's shares per share of ``day``: the splits after it."""
        out = 1.0
        for s in splits:
            if s.ex_date > day:
                out *= s.ratio
        return out

    buys = _by_day(fills, "buy", factor)
    sales = _by_day(fills, "sell", factor)
    out: list[Disposal] = []

    def dispose(
        sale: _Side,
        quantity: float,
        rule: Matching,
        parts: tuple[CostPart, ...],
        open_fill_id: int,
    ) -> None:
        sale.left -= quantity
        out.append(
            Disposal(
                ticker=ticker,
                kind="long",
                quantity=quantity / factor(sale.day),
                acquired=min(p.day for p in parts),
                disposed=sale.day,
                proceeds=sale.per_share * quantity,
                cost_basis=sum(p.amount for p in parts),
                wash_sale_disallowed=0.0,
                currency=sale.currency,
                open_fill_id=open_fill_id,
                close_fill_id=sale.fill_id,
                matching=rule,
                cost_parts=parts,
                cost_known=all(p.known for p in parts),
            )
        )

    def match(sale: _Side, buy: _Side, rule: Matching) -> None:
        quantity = min(sale.left, buy.left)
        if quantity <= _EPS:
            return
        buy.left -= quantity
        part = CostPart(buy.day, buy.currency, buy.per_share * quantity, buy.known)
        dispose(sale, quantity, rule, (part,), buy.fill_id)

    for sale in sales:
        for buy in buys:
            if buy.known and buy.day == sale.day:
                match(sale, buy, "same_day")
    for sale in sales:
        for buy in buys:
            # an exercise is no sale, so a later buy never supplies its cost
            if (
                buy.known
                and sale.settles_into is None
                and sale.day < buy.day <= sale.day + MATCH_WINDOW
            ):
                match(sale, buy, "thirty_days")

    pool = _Pool()
    short: list[_Side] = []
    # Same-day buys and sales have met already, so only one of the two has
    # shares left on any day.
    for event in sorted([*buys, *sales], key=lambda s: (s.day, s.fill_id)):
        if event.side == "buy":
            for sale in short:
                match(sale, event, "later_buy")
            short = [s for s in short if s.left > _EPS]
            # contracts the book never opened leave nothing behind
            if event.left > _EPS and event.settles_into is None:
                pool.add(event)
            continue
        quantity = min(event.left, pool.quantity)
        if quantity > _EPS:
            first = pool.first_fill_id
            dispose(event, quantity, "section_104", pool.take(quantity), first)
        if event.left > _EPS and event.settles_into is None:
            short.append(event)

    held: list[OpenLot] = []
    if pool.quantity > _EPS:
        parts = tuple(pool.parts)
        held.append(
            OpenLot(
                ticker=ticker,
                kind="long",
                quantity=pool.quantity,
                acquired=min(p.day for p in parts),
                per_share=sum(p.amount for p in parts) / pool.quantity,
                wash_sale_adjustment=0.0,
                currency=parts[-1].currency,
                open_fill_id=pool.first_fill_id,
                matching="section_104",
                cost_parts=parts,
                cost_known=all(p.known for p in parts),
            )
        )
    held.extend(
        OpenLot(
            ticker=ticker,
            kind="short",
            quantity=s.left,
            acquired=s.day,
            per_share=s.per_share,
            wash_sale_adjustment=0.0,
            currency=s.currency,
            open_fill_id=s.fill_id,
        )
        for s in short
    )
    return out, held


def _by_day(fills: Sequence[TaxFill], side: str, factor: Callable[[date], float]) -> list[_Side]:
    """The buys or the sales as one transaction per day and currency. A
    buy's fee adds to its cost, a sale's comes off its proceeds. Contracts
    that became shares stay apart, one group per stock fill, and so do
    shares of unknown cost."""
    fee_sign = 1.0 if side == "buy" else -1.0
    days: dict[tuple[date, str | None, int | None, bool], _Side] = {}
    for f in fills:
        if f.side != side:
            continue
        group = days.setdefault(
            (f.day, f.currency, f.settles_into, f.cost_known),
            _Side(side, f.day, f.currency, settles_into=f.settles_into, known=f.cost_known),
        )
        shares = f.quantity * factor(f.day)
        group.fill_id = f.id
        group.quantity += shares
        group.left += shares
        group.money += f.price * f.quantity + fee_sign * f.fee
    return sorted(days.values(), key=lambda s: (s.day, s.fill_id))
