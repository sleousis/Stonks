"""Event evidence of an ``investments_swing`` candidate: what the report
says about a gap, a drop, its peers, its options and its funds
(docs/strategies/investments-swing.md, "Event evidence").

The playbook asks for these facts next to a candidate and says in each case
that they rank nothing and decide nothing on their own. So they are report
evidence only: no gate and no score reads them, and ``event_evidence=False``
switches them off.

- ``gap`` (R-54-1): the regular open of the last report's reaction session
  against the close before it, and how much of the gap the close kept.
  ``held`` (at least half kept) and ``sold_off`` are told apart. Daily bars
  never show the first intraday trigger, so it is ``unknown``.
- ``drop_cause`` (R-53-1), for a rebound: ``documented_adverse_news`` when a
  clearly negative article or an earnings miss came out during the fall,
  else ``unknown``. An unknown cause is never called a liquidity squeeze or
  an institutional sale.
- ``peers`` (R-3476-1): names of the same sector ETF that reported in the
  last five sessions, with the day, the surprise and the price change since
  the close before. No direction is inferred for the candidate.
- ``put_call`` (R-1363-1): the put to call volume ratio of the last day
  with option volume against the stock's own median. No threshold.
- ``funds`` (R-100-1, R-140-1): funds whose last two known holdings lists
  changed the stock's weight, with both dates. A weight also moves with
  prices, so ``basis`` says ``weight``: it is not a share count.

**Point in time (P12).** An article counts from ``published_at``, a report
from the moment it came out, a holdings list from ``known_at`` and an
option day once it is before the decision day or its session has closed.
Every reader fails soft: a missing table or no row is ``unavailable``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, cast

import numpy as np
import pandas as pd

from stonks.strategies._common import LakeBarCaches
from stonks.strategies.examples._swing_data import (
    Spec,
    bar_cache,
    base_lake,
    daily_bars,
    decision_day,
    reach,
    warn_once,
)
from stonks.strategies.examples._swing_events import _known_reports, _surprise, reaction_days
from stonks.strategies.examples._swing_types import Plan

__all__ = ["event_evidence", "evidence_classic_values", "evidence_params"]

#: An article at or under this sentiment (-1 to 1) is clearly negative. An
#: assumption: the playbook gives no number.
ADVERSE_SENTIMENT = -0.5
#: Share of the gap the close must keep to count as held (an assumption).
HELD_SHARE = 0.5
#: Sessions a peer's report stays of interest (an assumption).
PEER_SESSIONS = 5
#: Option days in the stock's own baseline, and the fewest that make one.
PUT_CALL_DAYS = 60
PUT_CALL_MIN_DAYS = 10
#: Peers and funds listed per candidate, the latest or largest first.
_SHOWN = 5
_DROP_SESSIONS = 63

SPEC = Spec(
    (
        "event_evidence",
        "bool",
        True,
        False,
        None,
        "Report the gap, drop cause, peer reports, put/call ratio and fund changes.",
    ),
)


def evidence_params() -> list[Any]:
    return SPEC.list()


def evidence_classic_values() -> dict[str, Any]:
    return SPEC.classic_values()


def event_evidence(
    lake: Any,
    plans: Mapping[str, Plan],
    as_of: Any,
    sector_of: Mapping[str, str | None],
    params: Mapping[str, Any],
    bar_caches: LakeBarCaches | None = None,
) -> dict[str, dict[str, Any]]:
    """``{ticker: evidence}`` of the candidates in ``plans`` (module doc);
    ``sector_of`` maps the whole universe to its sector ETF. Empty when
    switched off. Never raises."""
    if not plans or not bool(SPEC.get(params, "event_evidence")):
        return {}
    names = list(plans)
    wanted = {sector_of.get(t) for t in names} - {None}
    peers = [t for t, etf in sector_of.items() if etf in wanted]
    reports = _reports(lake, [*names, *peers], as_of)
    articles = _articles(lake, names, as_of)
    ratios = _put_call(lake, names, as_of)
    funds = _fund_changes(lake, names, as_of)
    cache = bar_cache(lake, bar_caches)
    out: dict[str, dict[str, Any]] = {}
    for t, plan in plans.items():
        try:
            found: dict[str, Any] = {
                "gap": _gap(reports, t, cache, as_of),
                "peers": _peers(reports, t, peers, sector_of, cache, as_of),
                "put_call": ratios.get(t, "unavailable"),
                "funds": funds.get(t, "unavailable"),
            }
            if plan.family == "rebound":
                found["drop_cause"] = _drop_cause(reports, articles, t, cache, as_of)
        except Exception as exc:
            warn_once("event_evidence_failed", ticker=t, error=str(exc))
            continue
        out[t] = found
    return out


# ---- reports ---------------------------------------------------------------------


def _reports(lake: Any, tickers: Sequence[str], as_of: Any) -> pd.DataFrame | None:
    """Known reports with their reaction day, oldest first."""
    frame = _known_reports(lake, list(dict.fromkeys(tickers)), as_of)
    if frame is None or frame.empty:
        return frame
    out = frame.assign(reaction=pd.to_datetime(reaction_days(frame)))
    return out.dropna(subset=["reaction"]).sort_values("reaction", kind="stable")


def _position(days: np.ndarray, day: Any) -> int:
    """The index of the first session on or after ``day``."""
    return int(np.searchsorted(days, np.datetime64(pd.Timestamp(day).isoformat()[:10], "D")))


def _gap(reports: pd.DataFrame | None, ticker: str, cache: Any, as_of: Any) -> Any:
    if reports is None or reports.empty:
        return "unavailable"
    rows = reports.loc[(reports["ticker"].astype(str) == ticker).to_numpy()]
    bars = daily_bars(cache, ticker, as_of, 130)
    if rows.empty or bars is None:
        return "unavailable"
    row = rows.iloc[-1]
    pos = _position(bars.stamps.astype("datetime64[D]"), row["reaction"])
    if pos <= 0 or pos >= len(bars.close):
        return "unavailable"
    before, opened, closed = (
        float(bars.close[pos - 1]),
        float(bars.open[pos]),
        float(bars.close[pos]),
    )
    gap = opened - before
    if before <= 0 or not math.isfinite(gap):
        return "unavailable"
    kept = (closed - before) / gap if abs(gap) > 1e-9 * before else None
    return {
        "session": str(bars.stamps[pos])[:10],
        "gap_pct": gap / before,
        "kept_share": kept,
        "state": None if kept is None else ("held" if kept >= HELD_SHARE else "sold_off"),
        "surprise": _surprise(row),
        "first_intraday_trigger": "unknown",
    }


def _peers(
    reports: pd.DataFrame | None,
    ticker: str,
    peers: Sequence[str],
    sector_of: Mapping[str, str | None],
    cache: Any,
    as_of: Any,
) -> Any:
    etf = sector_of.get(ticker)
    if reports is None or reports.empty or etf is None:
        return "unavailable"
    group = {p for p in peers if p != ticker and sector_of.get(p) == etf}
    since = np.busday_offset(
        np.datetime64(decision_day(as_of), "D"), -PEER_SESSIONS, roll="backward"
    )
    recent = reports.loc[
        (
            reports["ticker"].astype(str).isin(list(group)) & (reports["reaction"] >= since)
        ).to_numpy()
    ]
    rows: list[dict[str, Any]] = []
    for _, row in recent.iloc[::-1].head(_SHOWN).iterrows():
        bars = daily_bars(cache, str(row["ticker"]), as_of, 30)
        change = None
        if bars is not None:
            pos = _position(bars.stamps.astype("datetime64[D]"), row["reaction"])
            if 0 < pos < len(bars.close):
                change = float(bars.close[-1] / bars.close[pos - 1] - 1)
        rows.append(
            {
                "ticker": str(row["ticker"]),
                "reaction_day": pd.Timestamp(row["reaction"]).date().isoformat(),
                "surprise": _surprise(cast(Any, row)),
                "change": change,
            }
        )
    return {"sector_etf": etf, "reported": len(recent), "latest": rows}


# ---- the cause of a drop -----------------------------------------------------------


def _articles(lake: Any, tickers: Sequence[str], as_of: Any) -> pd.DataFrame | None:
    stamp = reach(lake, as_of)
    return _query(
        lake,
        "news_unavailable",
        "SELECT ticker, published_at, sentiment FROM news"
        " WHERE ticker = ANY(?) AND published_at > ? AND published_at <= ?",
        [list(tickers), stamp - timedelta(days=2 * _DROP_SESSIONS), stamp],
    )


def _drop_cause(
    reports: pd.DataFrame | None,
    articles: pd.DataFrame | None,
    ticker: str,
    cache: Any,
    as_of: Any,
) -> Any:
    bars = daily_bars(cache, ticker, as_of, _DROP_SESSIONS)
    if bars is None:
        return "unavailable"
    top = np.datetime64(bars.stamps[int(np.argmax(bars.high))], "D")
    checked: list[str] = []
    if reports is not None and not reports.empty:
        rows = reports.loc[(reports["ticker"].astype(str) == ticker).to_numpy()]
        if not rows.empty:
            checked.append("earnings")
        for _, row in rows.loc[(rows["reaction"] >= top).to_numpy()].iterrows():
            surprise = _surprise(cast(Any, row))
            if surprise is not None and surprise < 0:
                return {
                    "cause": "documented_adverse_news",
                    "source": "earnings",
                    "day": pd.Timestamp(row["reaction"]).date().isoformat(),
                }
    if articles is not None and not articles.empty:
        mine = articles.loc[(articles["ticker"].astype(str) == ticker).to_numpy()]
        if not mine.empty:
            checked.append("news")
        published = pd.to_datetime(mine["published_at"])
        bad = mine.loc[
            ((published >= top) & (mine["sentiment"] <= ADVERSE_SENTIMENT)).to_numpy()
        ].sort_values("published_at")
        if not bad.empty:
            return {
                "cause": "documented_adverse_news",
                "source": "news",
                "day": pd.Timestamp(bad.iloc[-1]["published_at"]).date().isoformat(),
            }
    return {"cause": "unknown", "checked": checked}


# ---- options and funds -------------------------------------------------------------


def _put_call(lake: Any, tickers: Sequence[str], as_of: Any) -> dict[str, dict[str, Any]]:
    """The last put to call volume ratio against the stock's own median."""
    last = _last_closed_day(lake, as_of)
    frame = _query(
        lake,
        "options_unavailable",
        'SELECT q.underlying, q.as_of, c."right" AS side, max(q.volume) AS volume'
        " FROM option_quotes q JOIN option_contracts c USING (contract_id)"
        " WHERE q.underlying = ANY(?) AND q.as_of > ? AND q.as_of <= ?"
        ' GROUP BY q.underlying, q.as_of, q.contract_id, c."right"',
        [list(tickers), last - timedelta(days=2 * PUT_CALL_DAYS), last],
    )
    if frame is None or frame.empty:
        return {}
    daily = frame.pivot_table(
        index=["underlying", "as_of"], columns="side", values="volume", aggfunc="sum"
    )
    if "put" not in daily or "call" not in daily:
        return {}
    daily = daily.loc[(daily["call"] > 0).to_numpy()]
    ratio = (daily["put"].fillna(0.0) / daily["call"]).sort_index()
    out: dict[str, dict[str, Any]] = {}
    for name, group in ratio.groupby(level=0):
        values = group.to_numpy()[-PUT_CALL_DAYS:]
        base = float(np.median(values)) if len(values) >= PUT_CALL_MIN_DAYS else None
        out[str(name)] = {
            "day": pd.Timestamp(group.index[-1][1]).date().isoformat(),
            "volume_ratio": float(values[-1]),
            "own_median": base,
            "days": len(values),
        }
    return out


def _last_closed_day(lake: Any, as_of: Any) -> Any:
    """The last day whose end-of-day option file can be known: the decision
    day once its close is within reach, else the day before."""
    stamp = reach(lake, as_of)
    day = stamp.date()
    closed = stamp >= datetime.combine(day, datetime.min.time()) + timedelta(hours=21)
    return day if closed else day - timedelta(days=1)


def _fund_changes(lake: Any, tickers: Sequence[str], as_of: Any) -> dict[str, dict[str, Any]]:
    """Weight changes between each fund's last two known holdings lists."""
    frame = _query(
        lake,
        "fund_holdings_unavailable",
        "WITH known AS ("
        "  SELECT * FROM fund_holdings_versions WHERE known_at <= ? AND fund IN ("
        "    SELECT DISTINCT fund FROM fund_holdings_versions WHERE holding = ANY(?))"
        "  QUALIFY row_number() OVER ("
        "    PARTITION BY fund, holding, as_of, source ORDER BY known_at DESC) = 1"
        "), lists AS ("
        "  SELECT fund, source, as_of, row_number() OVER ("
        "    PARTITION BY fund, source ORDER BY as_of DESC) AS age"
        "  FROM (SELECT DISTINCT fund, source, as_of FROM known)"
        "), pairs AS ("
        "  SELECT a.fund, a.source, a.as_of AS last_day, b.as_of AS prior_day"
        "  FROM lists a JOIN lists b USING (fund, source) WHERE a.age = 1 AND b.age = 2"
        "), held AS (SELECT * FROM known WHERE NOT removed AND holding = ANY(?))"
        " SELECT p.fund, h.holding, p.last_day, p.prior_day,"
        "  coalesce(max(h.weight) FILTER (WHERE h.as_of = p.last_day), 0) AS last_weight,"
        "  coalesce(max(h.weight) FILTER (WHERE h.as_of = p.prior_day), 0) AS prior_weight"
        " FROM pairs p JOIN held h ON h.fund = p.fund AND h.source = p.source"
        "  AND h.as_of IN (p.last_day, p.prior_day)"
        " GROUP BY p.fund, h.holding, p.last_day, p.prior_day",
        [reach(lake, as_of), list(tickers), list(tickers)],
    )
    if frame is None or frame.empty:
        return {}
    frame = frame.assign(change=frame["last_weight"] - frame["prior_weight"])
    out: dict[str, dict[str, Any]] = {}
    for name, group in frame.groupby("holding"):
        moved = group.loc[(group["change"].abs() > 1e-12).to_numpy()]
        order = moved["change"].abs().sort_values(ascending=False, kind="stable").index
        out[str(name)] = {
            "basis": "weight",
            "funds": len(group),
            "up": int((moved["change"] > 0).sum()),
            "down": int((moved["change"] < 0).sum()),
            "largest": [
                {
                    "fund": str(r["fund"]),
                    "from": pd.Timestamp(r["prior_day"]).date().isoformat(),
                    "to": pd.Timestamp(r["last_day"]).date().isoformat(),
                    "change": float(r["change"]),
                    "new": float(r["prior_weight"]) == 0.0,
                }
                for _, r in moved.loc[order].head(_SHOWN).iterrows()
            ],
        }
    return out


def _query(lake: Any, event: str, sql: str, params: list[Any]) -> pd.DataFrame | None:
    """Rows of a table the point-in-time view does not serve, filtered by
    the decision in ``sql`` itself."""
    reader = getattr(base_lake(lake), "sql", None)
    if not callable(reader):
        return None
    try:
        frame = reader(sql, params)
    except Exception as exc:
        warn_once(event, error=str(exc))
        return None
    return frame if isinstance(frame, pd.DataFrame) else None
