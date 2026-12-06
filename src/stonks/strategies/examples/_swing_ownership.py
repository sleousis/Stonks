"""Insider and institutional evidence of the ``investments_swing``
playbook engine (docs/strategies/investments-swing.md, design section
4.3). Rank only: ownership never passes or fails a gate (R-1938-1,
R-1940-1).

:func:`ownership` returns per ticker:

- ``declared_buyers``: distinct insiders with a declared purchase (Form 4
  code ``P``) accepted in the ``insider_days`` before the decision. Code
  ``P`` covers open-market and private purchases, and the lake records
  neither the venue nor the source of funds, so ``open_market`` is always
  ``unconfirmed`` (R-33-1, R-1050-1). Awards, options and gifts are not
  buying (R-1050-1, R-1937-1). Amended filings repeat a trade, so rows
  equal on owner, day, code, shares and price count once.
- ``insider_cluster``: the most distinct buyers inside any 30 day span of
  the window (cluster buying, R-1936-1, R-1939-1).
- ``purchase_holding_share``: the largest purchase as a share of that
  insider's holding after it (``shares / post_transaction_amount``), so a
  purchase large for its owner weighs more than a token one (R-1050-1:
  judge size by the insider's holdings, never a universal threshold).
- ``sellers`` and ``sale_holding_share``: insiders with open-market sales
  (code ``S``) and the largest share of a holding sold
  (``shares / (shares + post_transaction_amount)``), reported for review
  with no materiality threshold (R-1050-1, R-1941-1). 10b5-1
  plans are not in the lake, so that flag is left out.
- ``inst_adding``, ``inst_cutting`` and ``inst_corroborated``: 13F filers
  whose share position rose (or is new) and fell between the latest two
  report periods visible at the decision (acceptance time ``known_at``,
  P12; R-1044-1, R-1052-1, R-1391-1, R-2083-1, R-2091-1).
  ``inst_corroborated`` needs 3 or more adding filers (an assumption).
  A filer missing from the latest period may simply not have filed yet,
  so it never counts as cutting.
- ``status``: ``unavailable`` when the lake has neither table's rows for
  the ticker (missing data, R-3005-1).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, cast

import numpy as np
import pandas as pd

from stonks.strategies.examples._swing_data import decision_day, reach, warn_once

__all__ = [
    "ownership",
    "ownership_classic_values",
    "ownership_params",
]

CORROBORATED_FILERS = 3
CLUSTER_DAYS = 30


def ownership_params() -> list[Any]:
    return []


def ownership_classic_values() -> dict[str, Any]:
    return {}


def _insiders(lake: Any, ticker: str, as_of: Any, days: int) -> dict[str, Any] | None:
    reader = getattr(lake, "get_insider_transactions", None)
    if not callable(reader):
        return None
    try:
        rows = reader(ticker)
    except Exception as exc:
        warn_once("insiders_failed", error=str(exc))
        return None
    if not isinstance(rows, pd.DataFrame) or rows.empty:
        return None
    top = pd.Timestamp(reach(lake, as_of))
    day = pd.Timestamp(decision_day(as_of))
    accepted = pd.Series(pd.to_datetime(rows["known_at"]), index=rows.index)
    filed = pd.Series(pd.to_datetime(rows["filing_date"]), index=rows.index)
    by_filing = filed + pd.Timedelta(days=1)
    known = accepted.where(accepted.notna(), by_filing)
    visible = (accepted.notna() & (accepted <= top)) | (accepted.isna() & (by_filing <= day))
    window = visible & (known > top - pd.Timedelta(days=days))
    keep = window.to_numpy()
    rows = cast(pd.DataFrame, rows.loc[keep]).assign(_known=known.to_numpy()[keep])
    if rows.empty:
        return {
            "declared_buyers": 0,
            "open_market": "unconfirmed",
            "insider_cluster": 0,
            "purchase_holding_share": None,
            "sellers": 0,
            "sale_holding_share": None,
        }
    owner = [
        str(cik) if isinstance(cik, str) and cik else f"name:{name}"
        for cik, name in zip(rows["owner_cik"], rows["owner_name"], strict=True)
    ]
    rows = rows.assign(_owner=owner).drop_duplicates(
        subset=["_owner", "transaction_date", "transaction_code", "shares", "price"]
    )
    buys = cast(pd.DataFrame, rows.loc[(rows["transaction_code"] == "P").to_numpy()])
    buyers = len(set(buys["_owner"]))
    cluster = 0
    if not buys.empty:
        traded = np.asarray(pd.to_datetime(buys["transaction_date"]), dtype="datetime64[ns]")
        seen = np.asarray(buys["_known"], dtype="datetime64[ns]")
        stamps = np.where(np.isnat(traded), seen, traded)
        owners = np.asarray(buys["_owner"], dtype=object)
        width = np.timedelta64(CLUSTER_DAYS, "D")
        for start in stamps:
            span = (stamps >= start) & (stamps < start + width)
            cluster = max(cluster, len(set(owners[span])))
    sales = cast(pd.DataFrame, rows.loc[(rows["transaction_code"] == "S").to_numpy()])
    with np.errstate(invalid="ignore", divide="ignore"):
        b_shares, b_after = _nums(buys, "shares"), _nums(buys, "post_transaction_amount")
        bought = b_shares / b_after
        s_shares, s_after = _nums(sales, "shares"), _nums(sales, "post_transaction_amount")
        sold = s_shares / (s_shares + s_after)
    return {
        "declared_buyers": buyers,
        "open_market": "unconfirmed",
        "insider_cluster": cluster,
        "purchase_holding_share": _max(bought),
        "sellers": int(sales["_owner"].nunique()) if not sales.empty else 0,
        "sale_holding_share": _max(sold),
    }


def _nums(frame: pd.DataFrame, col: str) -> np.ndarray:
    if col not in frame:
        return np.full(len(frame), np.nan)
    return np.asarray(pd.to_numeric(frame[col], errors="coerce"), dtype=float)


def _max(values: np.ndarray) -> float | None:
    """The largest finite share in ``[0, 1]``, or ``None``."""
    v = values[np.isfinite(values) & (values >= 0)]
    return float(min(v.max(), 1.0)) if len(v) else None


def _holdings(lake: Any, ticker: str, as_of: Any) -> dict[str, Any] | None:
    reader = getattr(lake, "get_institutional_holdings", None)
    if not callable(reader):
        return None
    try:
        rows = reader(ticker=ticker)
    except Exception as exc:
        warn_once("holdings_failed", error=str(exc))
        return None
    if not isinstance(rows, pd.DataFrame) or rows.empty:
        return None
    known = pd.to_datetime(rows["known_at"])
    rows = rows.loc[(known.notna() & (known <= pd.Timestamp(reach(lake, as_of)))).to_numpy()]
    if "put_call" in rows:
        rows = rows[rows["put_call"].isna() | (rows["put_call"].astype(str) == "")]
    if rows.empty:
        return None
    periods = sorted(pd.to_datetime(rows["report_period"]).dropna().unique())
    if len(periods) < 2:
        return {"inst_adding": 0, "inst_cutting": 0, "inst_corroborated": False}
    last, prev = periods[-1], periods[-2]
    stamp = pd.to_datetime(rows["report_period"])
    # the latest amendment of a filer's period wins: sum lines of its last filing
    rows = rows.assign(_period=stamp)

    def positions(period: Any) -> pd.Series:
        sub = rows[rows["_period"] == period]
        if sub.empty:
            return pd.Series(dtype=float)
        latest = sub.sort_values("known_at").groupby("filer_cik")["accession_number"].last()
        sub = sub[sub["accession_number"].isin(set(latest))]
        return sub.groupby("filer_cik")["amount"].sum()

    now, before = positions(last), positions(prev)
    common = now.index.intersection(before.index)
    new = now.index.difference(before.index)
    adding = int((now[common] > before[common]).sum()) + len(new)
    cutting = int((now[common] < before[common]).sum())
    return {
        "inst_adding": adding,
        "inst_cutting": cutting,
        "inst_corroborated": adding >= CORROBORATED_FILERS,
        "inst_period": pd.Timestamp(last).date(),
    }


def ownership(
    lake: Any, tickers: Sequence[str], as_of: Any, params: Mapping[str, Any]
) -> dict[str, Mapping[str, Any]]:
    """``{ticker: evidence}`` (module doc). Never raises."""
    days = int(params.get("insider_days", 90))
    out: dict[str, Mapping[str, Any]] = {}
    for t in dict.fromkeys(tickers):
        try:
            ins = _insiders(lake, t, as_of, days)
            inst = _holdings(lake, t, as_of)
        except Exception as exc:
            warn_once("ownership_failed", error=str(exc))
            ins = inst = None
        row: dict[str, Any] = {}
        if ins is not None:
            row.update(ins)
        if inst is not None:
            row.update(inst)
        row["status"] = "available" if row else "unavailable"
        out[t] = row
    return out
