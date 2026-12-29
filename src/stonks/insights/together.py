"""What moves together and what carries the risk (principle P33: count bets,
not positions).

Pure analysis over one table of daily returns that cover the same days
(:func:`stonks.portfolio.returns.shared_returns`) and the money in each
holding, both in one currency:

- **Likeness** of two holdings is the correlation of their daily returns, with
  the 95% range the number of days allows (Fisher's z).
- **Risk share** of a holding is the part of the whole's day-to-day variance
  it brings, ``w_i (Σw)_i / w'Σw``. The shares sum to 1. A holding that moves
  against the rest has a negative one: it takes risk away.
- **Groups** are holdings that move closely together, joined while the average
  likeness between them stays at :data:`GROUP_LIKENESS` or above.
- **Companies** split each fund into what it owns. A fund's return less that
  of its listed companies stays as "the rest of the fund", so the split adds
  up to the same risk and nothing is assumed about what no price explains.

Nothing here gives advice: a figure says what the past days did, for the
holdings of today.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field
from scipy.cluster.hierarchy import fcluster, leaves_list, linkage
from scipy.spatial.distance import squareform

from stonks.funds import FundSnapshot
from stonks.portfolio.covariance import get_estimator
from stonks.portfolio.diversification import (
    component_shares,
    independent_bets,
    risk_contributions,
)

#: Average likeness from which holdings count as one group.
GROUP_LIKENESS = 0.6
#: Most names the grid holds, the ones with the largest risk shares.
GRID_NAMES = 24
#: Pairs in the lists of the most and the least alike.
LISTED_PAIRS = 12
#: Companies listed inside funds. The rest are summed into one line.
LISTED_COMPANIES = 25
#: Share of the invested money that needs figures before the whole gets one.
MIN_MEASURED = 0.8
#: 97.5% point of the normal distribution, for a 95% range.
_Z95 = 1.959964


class PairLikeness(BaseModel):
    """How alike two holdings moved, day by day."""

    a: str
    b: str
    alike: float = Field(
        description="Correlation of the daily returns: 1 moves as one, 0 unrelated, -1 opposite."
    )
    low: float = Field(description="Low end of its 95% range for this many days.")
    high: float = Field(description="High end of its 95% range.")
    same_companies: float | None = Field(
        default=None,
        description="With a fund in the pair: the share of the two that is the same companies, "
        "by the funds' stored lists. Null when no list is stored.",
    )


class MoveGroup(BaseModel):
    """Holdings that move closely together, so they act like one."""

    tickers: list[str]
    alike: float = Field(description="Average likeness of its pairs.")
    money_share: float | None
    risk_share: float


class HoldingRisk(BaseModel):
    ticker: str
    name: str | None = None
    value: float | None = Field(description="Money in it.")
    currency: str = Field(description="Currency of value: the answer's.")
    money_share: float | None = Field(
        description="value / everything, cash included. A short holding is negative."
    )
    risk_share: float | None = Field(
        description="Its part of the day-to-day risk. The parts sum to 1. Negative: it takes "
        "risk away. Null when it could not be measured (see left_out)."
    )
    yearly_swing: float | None = Field(
        description="Its own yearly volatility (0.2 = a typical year stays within 20% of its "
        "average), null when not measured."
    )
    closest: str | None = Field(default=None, description="The holding it moves most like.")
    closest_alike: float | None = None


class WholeRisk(BaseModel):
    """Everything held, seen as one."""

    holdings: int = Field(description="Holdings behind the figures.")
    independent_bets: float | None = Field(
        description="How many equal, unrelated holdings would spread risk as well (the square "
        "of the diversification ratio). Null when too little could be measured."
    )
    yearly_swing: float | None = Field(
        description="Yearly volatility of today's holdings over these days, cash included."
    )
    largest: str | None = Field(description="The holding with the largest risk share.")
    largest_risk_share: float | None
    measured_share: float = Field(
        description="Part of the invested money that has figures (1 = all)."
    )


class CompanyRisk(BaseModel):
    """One company through every way it is held, or what is left of a fund."""

    kind: Literal["company", "rest_of_fund", "others"]
    ticker: str = Field(description="The company, or the fund for the rest of it.")
    name: str | None = None
    money_share: float | None
    risk_share: float
    direct_share: float | None = Field(description="Part of money_share held directly.")
    funds: list[str] = Field(default_factory=list, description="Funds it is held through.")
    count: int = Field(default=1, description="Companies in the line (more than 1 for others).")


@dataclass(frozen=True)
class RiskSplit:
    """Risk of ``values`` over shared ``returns``."""

    shares: dict[str, float]
    swings: dict[str, float]
    whole: WholeRisk


# ---- likeness ------------------------------------------------------------------------


def likeness_range(alike: float, days: int) -> tuple[float, float]:
    """The 95% range of a correlation over ``days`` returns (Fisher's z)."""
    if days <= 3:
        return -1.0, 1.0
    if abs(alike) >= 1.0:
        return alike, alike
    centre, half = math.atanh(alike), _Z95 / math.sqrt(days - 3)
    return math.tanh(centre - half), math.tanh(centre + half)


def likeness_table(returns: pd.DataFrame) -> pd.DataFrame:
    """Correlation of every pair of columns. A column that never moves has no
    likeness to anything and is left out. Empty with fewer than two others."""
    moving = [c for c in returns.columns if float(cast(Any, returns[c]).std(ddof=1)) > 1e-12]
    if len(moving) < 2:
        return pd.DataFrame(dtype=float)
    table = np.clip(np.corrcoef(returns[moving].to_numpy(dtype=float), rowvar=False), -1.0, 1.0)
    return pd.DataFrame(table, index=moving, columns=moving)


def pairs_of(
    table: pd.DataFrame,
    days: int,
    funds: Mapping[str, FundSnapshot],
    *,
    take: int | None = None,
    least: bool = False,
) -> list[PairLikeness]:
    """The pairs of ``table``, most alike first (``least``: the other way),
    the first ``take`` of them."""
    names = [str(c) for c in table.columns]
    left, right = np.triu_indices(len(names), k=1)
    values = table.to_numpy(dtype=float)[left, right]
    order = np.argsort(values if least else -values, kind="stable")[:take]
    out = []
    for k in order:
        a, b, alike = names[left[k]], names[right[k]], float(values[k])
        low, high = likeness_range(alike, days)
        out.append(
            PairLikeness(
                a=a,
                b=b,
                alike=alike,
                low=low,
                high=high,
                same_companies=same_companies(a, b, funds),
            )
        )
    return out


def same_companies(a: str, b: str, funds: Mapping[str, FundSnapshot]) -> float | None:
    """How much of two holdings is the same companies: for two funds the
    weight they share, for a fund and a company its weight in the fund.
    ``None`` when neither has a stored list."""
    if a not in funds and b not in funds:
        return None
    left = funds[a].shares() if a in funds else {a: 1.0}
    right = funds[b].shares() if b in funds else {b: 1.0}
    if len(left) > len(right):
        left, right = right, left
    return sum(min(w, right[k]) for k, w in left.items() if k in right)


def alike_order(table: pd.DataFrame) -> list[str]:
    """The names with the ones that move alike next to each other."""
    names = [str(c) for c in table.columns]
    if len(names) < 3:
        return names
    return [names[i] for i in leaves_list(_tree(table, ordered=True))]


def move_groups(
    table: pd.DataFrame, values: Mapping[str, float], total: float, shares: Mapping[str, float]
) -> list[MoveGroup]:
    """Groups of two or more that move closely together, the one with the
    most risk first."""
    names = [str(c) for c in table.columns]
    if len(names) < 2:
        return []
    labels = fcluster(_tree(table), t=1.0 - GROUP_LIKENESS, criterion="distance")
    found: dict[int, list[str]] = {}
    for name, label in zip(names, labels, strict=True):
        found.setdefault(int(label), []).append(name)
    out = []
    for members in found.values():
        if len(members) < 2:
            continue
        inner = table.loc[members, members].to_numpy(dtype=float)
        out.append(
            MoveGroup(
                tickers=sorted(members, key=lambda t: (-shares.get(t, 0.0), t)),
                alike=float(inner[np.triu_indices(len(members), k=1)].mean()),
                money_share=_part(sum(values[t] for t in members), total),
                risk_share=sum(shares.get(t, 0.0) for t in members),
            )
        )
    return sorted(out, key=lambda g: (-g.risk_share, g.tickers))


def _tree(table: pd.DataFrame, *, ordered: bool = False) -> np.ndarray:
    distance = 1.0 - table.to_numpy(dtype=float)
    distance = np.clip(0.5 * (distance + distance.T), 0.0, 2.0)
    np.fill_diagonal(distance, 0.0)
    flat = squareform(distance, checks=False)
    return linkage(flat, method="average", optimal_ordering=ordered)


# ---- risk ----------------------------------------------------------------------------


def days_per_year(returns: pd.DataFrame, first_day: pd.Timestamp) -> float:
    """Returns a year at the pace of these days, so shares, coins and a mix
    of markets are each put on a yearly footing by their own calendar."""
    span = (returns.index[-1] - first_day).days
    return len(returns) * 365.25 / span if span > 0 else 252.0


def split_risk(
    returns: pd.DataFrame,
    values: Mapping[str, float],
    *,
    total: float,
    per_year: float,
    unmeasured: float = 0.0,
) -> RiskSplit:
    """Each holding's share of the risk of ``values`` (money, signed) over
    ``returns``, and the figures of the whole. ``total`` is everything, cash
    included. ``unmeasured`` is the money in holdings without returns: past
    a fifth of what is invested, the whole gets no figure."""
    names = [t for t in returns.columns if values.get(t)]
    money = np.array([values[t] for t in names], dtype=float)
    gross = float(np.abs(money).sum())
    measured = gross / (gross + abs(unmeasured)) if gross else 0.0
    if not names:
        return RiskSplit({}, {}, _nothing(measured))
    cov = get_estimator("sample").estimate(cast(pd.DataFrame, returns[names]))
    shares = dict(zip(names, risk_contributions(money, cov).tolist(), strict=True))
    swings = {
        t: float(s) for t, s in zip(names, np.sqrt(np.diag(cov) * per_year).tolist(), strict=True)
    }
    if measured < MIN_MEASURED:
        return RiskSplit(shares, swings, _nothing(measured, holdings=len(names)))
    largest = max(names, key=lambda t: (shares[t], t))
    variance = max(float(money @ cov @ money), 0.0)
    whole = WholeRisk(
        holdings=len(names),
        independent_bets=independent_bets(money, cov),
        yearly_swing=math.sqrt(variance * per_year) / total if total > 0 else None,
        largest=largest,
        largest_risk_share=shares[largest],
        measured_share=measured,
    )
    return RiskSplit(shares, swings, whole)


def _nothing(measured: float, *, holdings: int = 0) -> WholeRisk:
    return WholeRisk(
        holdings=holdings,
        independent_bets=None,
        yearly_swing=None,
        largest=None,
        largest_risk_share=None,
        measured_share=measured,
    )


# ---- inside funds --------------------------------------------------------------------


def companies_by_money(
    values: Mapping[str, float], funds: Mapping[str, FundSnapshot]
) -> dict[str, float]:
    """Money in each company held through the funds of ``values``."""
    out: dict[str, float] = {}
    for fund, snap in funds.items():
        for holding, share in snap.shares().items():
            out[holding] = out.get(holding, 0.0) + values.get(fund, 0.0) * share
    return out


def company_risk(
    returns: pd.DataFrame,
    values: Mapping[str, float],
    funds: Mapping[str, FundSnapshot],
    inside: pd.DataFrame,
    *,
    total: float,
    names: Mapping[str, str | None],
    top: int = LISTED_COMPANIES,
) -> list[CompanyRisk]:
    """Risk shares with each fund split into the companies ``inside`` has
    returns for, over the same days. What a fund did beyond them is the rest
    of that fund. The lines sum to 1, the largest first."""
    held = [t for t in returns.columns if values.get(t)]
    split = {f: s for f, s in funds.items() if f in held}
    gains: dict[tuple[str, str], np.ndarray] = {}
    money: dict[tuple[str, str], float] = {}
    direct: dict[str, float] = {}
    through: dict[str, set[str]] = {}

    def add(kind: str, key: str, gain: np.ndarray, value: float) -> None:
        at = (kind, key)
        gains[at] = gains.get(at, 0.0) + gain
        money[at] = money.get(at, 0.0) + value

    for ticker in held:
        gain = values[ticker] * returns[ticker].to_numpy(dtype=float)
        if ticker not in split:
            add("company", ticker, gain, values[ticker])
            direct[ticker] = direct.get(ticker, 0.0) + values[ticker]
            continue
        rest, rest_money = gain, values[ticker]
        for company, share in split[ticker].shares().items():
            if company not in inside.columns:
                continue
            part = values[ticker] * share
            moved = part * inside[company].to_numpy(dtype=float)
            add("company", company, moved, part)
            through.setdefault(company, set()).add(ticker)
            rest, rest_money = rest - moved, rest_money - part
        add("rest_of_fund", ticker, rest, rest_money)
    if not gains:
        return []
    keys = list(gains)
    shares = component_shares(np.column_stack([gains[k] for k in keys]))
    rows = [
        CompanyRisk(
            kind=kind,  # type: ignore[arg-type]
            ticker=key,
            name=names.get(key),
            money_share=_part(money[(kind, key)], total),
            risk_share=float(share),
            direct_share=_part(direct.get(key, 0.0), total) if kind == "company" else None,
            funds=sorted(through.get(key, ())) if kind == "company" else [],
        )
        for (kind, key), share in zip(keys, shares, strict=True)
    ]
    # the rest of each fund always shows: it is what no company explains
    companies = sorted(
        (r for r in rows if r.kind == "company"), key=lambda r: (-abs(r.risk_share), r.ticker)
    )
    listed, others = companies[:top], companies[top:]
    listed += [r for r in rows if r.kind == "rest_of_fund"]
    listed.sort(key=lambda r: (-r.risk_share, r.ticker))
    if others:
        listed.append(_sum_up(others))
    return listed


def _sum_up(rows: Sequence[CompanyRisk]) -> CompanyRisk:
    def add(parts: Iterable[float | None]) -> float | None:
        known = [p for p in parts if p is not None]
        return sum(known) if known else None

    return CompanyRisk(
        kind="others",
        ticker="",
        money_share=add(r.money_share for r in rows),
        risk_share=sum(r.risk_share for r in rows),
        direct_share=add(r.direct_share for r in rows),
        count=len(rows),
    )


def _part(value: float, total: float) -> float | None:
    return value / total if total > 0 else None
