"""Splits between a plan's list and the purchase (REQ-LEAD-PLAN-12).

Every line of a list counts its shares as they were on ``basis_date``. A
split with a later ex-date changes what one share is, so once a day, and
before the person marks a line, :func:`apply_splits` brings each line up
to date, once per split:

- a line not bought yet is worked out again: the same part of the company
  in new shares, rounded down, at the newest price. What it said before is
  kept (``listed_shares``, ``listed_price``) to ask about a fill;
- a line bought already keeps its record as it was. ``split_factor`` says
  how many of today's shares one of its shares is, and the plan's holdings
  count with it.

When the person marks a line that a split changed, the numbers they type
can be in old or in new shares. :func:`looks_old` compares them with both,
and :class:`SplitQuestion` asks before anything is stored.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK, iso_now
from stonks.core.corporate_actions import Split
from stonks.store.state import SqliteState

__all__ = ["SplitQuestion", "apply_splits", "looks_old", "split_shares", "splits_needed"]

_EPS = 1e-9


@dataclass(frozen=True)
class _Side:
    shares: float
    price: float | None


class SplitQuestion(ValueError):
    """The numbers typed for a line look like shares from before its split."""

    def __init__(self, ticker: str, factor: float, before: _Side, after: _Side) -> None:
        self.ticker = ticker
        #: New shares per old share.
        self.factor = factor
        self.before = before
        self.after = after
        super().__init__(
            f"{ticker} split after this list was made. Were the shares you typed counted before"
            " the split or after it?"
        )


def split_shares(shares: float, ratio: float) -> float:
    """``shares`` after a split of ``ratio`` new shares per old one. Whole
    shares stay whole, rounded down: the broker pays the rest in cash."""
    scaled = shares * ratio
    if float(shares).is_integer():
        return float(math.floor(scaled + _EPS))
    return round(scaled, 8)


def splits_needed(state: SqliteState, plan_id: str) -> tuple[list[str], date | None]:
    """The tickers of the plan's lines and the oldest day they count from."""
    rows = state.sql(
        "SELECT ticker, MIN(COALESCE(basis_date, trade_date)) AS since FROM invest_plan_lines"
        " WHERE plan_id = ? AND status IN ('open', 'done', 'changed', 'ordered')"
        " GROUP BY ticker ORDER BY ticker",
        [plan_id],
    )
    if not rows:
        return [], None
    return [r["ticker"] for r in rows], min(date.fromisoformat(r["since"]) for r in rows)


def apply_splits(
    state: SqliteState,
    plan_id: str,
    splits: Sequence[Split],
    today: date,
    price: Callable[[str], tuple[float, date] | None],
) -> int:
    """Bring the plan's lines up to ``today`` (module doc). Returns how many
    lines changed. ``price`` gives a ticker's newest close and its day."""
    changed = 0
    for split in sorted(splits, key=lambda s: (s.ex_date, s.ticker)):
        if split.ex_date > today:
            continue
        rows = state.sql(
            "SELECT * FROM invest_plan_lines WHERE plan_id = ? AND ticker = ?"
            " AND COALESCE(basis_date, trade_date) < ?",
            [plan_id, split.ticker, split.ex_date.isoformat()],
        )
        for row in rows:
            values = _after(dict(row), split, price)
            sets = ", ".join(f"{k} = ?" for k in values)
            with state.transaction():
                cur = state.execute(
                    f"UPDATE invest_plan_lines SET {sets} WHERE plan_id = ? AND due_date = ?"
                    " AND ticker = ? AND COALESCE(basis_date, trade_date) < ?",
                    [
                        *values.values(),
                        plan_id,
                        row["due_date"],
                        row["ticker"],
                        split.ex_date.isoformat(),
                    ],
                )
            changed += int(cur.rowcount or 0) if row["status"] != "skipped" else 0
    return changed


def _after(
    row: Mapping[str, Any], split: Split, price: Callable[[str], tuple[float, date] | None]
) -> dict[str, Any]:
    values: dict[str, Any] = {
        "basis_date": split.ex_date.isoformat(),
        "split_factor": float(row["split_factor"] or 1.0) * split.ratio,
        "updated_at": iso_now(SYSTEM_CLOCK),
    }
    if row["status"] != "open":
        return values
    old_price = row["price"]
    quote = price(split.ticker)
    if quote is not None and quote[1] >= split.ex_date:
        new_price, day = quote[0], quote[1].isoformat()
    else:  # no close since the split yet: the old one in new shares
        new_price = float(old_price) / split.ratio if old_price else None
        day = row["price_date"]
    shares = split_shares(float(row["shares"] or 0.0), split.ratio)
    values |= {
        "shares": shares,
        "price": new_price,
        "price_date": day,
        "money": round(shares * new_price, 2) if new_price else row["money"],
        "listed_shares": row["listed_shares"] or row["shares"],
        "listed_price": row["listed_price"] or old_price,
    }
    if shares <= 0:
        values |= {"status": "skipped", "reason": "below_one_share", "money": 0.0}
    return values


def _nearer(value: float, one: float | None, other: float | None) -> bool:
    """Whether ``value`` is nearer to ``one`` than to ``other``, in ratio."""
    if not (value > 0 and one and one > 0 and other and other > 0):
        return False
    return abs(math.log(value / one)) < abs(math.log(value / other))


def looks_old(
    line: Mapping[str, Any], *, shares: float | None, price: float | None
) -> SplitQuestion | None:
    """The question to ask when what was typed for ``line`` fits its shares
    from before the split better than after it, else ``None``."""
    factor = float(line["split_factor"] or 1.0)
    if line["status"] not in ("open", "skipped") or abs(factor - 1.0) < _EPS:
        return None
    new = _Side(float(line["shares"] or 0.0), line["price"])
    old = _Side(
        float(line["listed_shares"] or 0.0),
        float(line["price"]) * factor if line["price"] else line["listed_price"],
    )
    by_price = price is not None and _nearer(price, old.price, new.price)
    by_shares = shares is not None and _nearer(shares, old.shares, new.shares)
    if by_price or by_shares:
        return SplitQuestion(str(line["ticker"]), factor, old, new)
    return None
