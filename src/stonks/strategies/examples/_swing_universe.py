"""Universe eligibility of the ``investments_swing`` playbook engine
(docs/strategies/investments-swing.md, design section 4.3).

:func:`eligibility` checks each candidate on the decision day. A check is
``pass``, ``fail``, ``unavailable`` or ``n/a``. Any ``fail`` blocks new
entries; it never touches a held position. Missing facts never earn a
pass (R-1330-1): an ``unavailable`` hard check (``price``,
``volume``, ``dollar_volume``, ``eu_turnover``, ``security_type``) also
blocks the entry, and the name stays watch only with the status
"evidence incomplete". Two checks are exceptions, and say why in their
note: ``otc`` reads today's exchange, which a backtest cannot know for a
past day (the profile has no history, P12), so before the profile row
was written it is ``unavailable`` and does not block (the bar-based price
and liquidity checks stand in); and ``history`` without a listing date
has nothing to compare, so it does not block either.

:func:`eligible_series` gives the same verdict for every bar of a US
window at once, from the window's own bars and the static profile: the
replay gate reads it instead of one lake read per past day.

Checks, all on with ``universe_gates`` (off in the classic preset):

- ``otc``: not an OTC or Pink listing (R-1769-1; the exchange codes are an
  assumption).
- ``price``: close at least ``min_price`` (R-4128-1) and $1 (R-1769-1).
  US listings only.
- ``volume`` and ``dollar_volume``: the mean volume, and the mean close
  times volume, of the 20 sessions before the bar at least
  ``min_avg_volume`` and ``min_dollar_volume`` (R-4128-1, R-95-1,
  R-714-1). US listings only.
- ``venue``: a European listing must trade in London, Amsterdam,
  Frankfurt (XETRA or F), Paris or Milan (R-1160-1).
- ``eu_turnover``: those listings need GBP 2.5m (London) or EUR 3m mean
  turnover over 20 sessions (R-4128-2). London quotes in pence (GBX) are
  converted. A quote currency other than the threshold's uses the lake's
  FX rate known on the day; without one the check is ``unavailable``.
- ``security_type``: common stock (or a depositary receipt of one) only,
  no funds (R-4128-3).
- ``history``: no inherited price history. A series whose bars start more
  than five sessions before the listing date (``ipo_date``) inside the
  last 252 sessions is a merged or renamed company's series, not a valid
  52 week history (R-4128-7). A ticker rename inside the window (the
  symbol change table) is reported only: a rename keeps the company.

Index first (``index_first``, R-326-1, R-328-1): each US scan starts from
the union of the S&P 500, Nasdaq-100, Dow 30 and Russell 2000 members
stored in the lake (``index_first_universes``). A name outside them is
admitted for a setup only when no member qualifies for that setup on the
day. MidCap 400 and Russell 1000 have no index source yet; a universe
id added to the list joins the union once stored.

Evidence, never a gate:

- ``index_member``: in the S&P 500 on the day (point in time, R-326-1).
- ``idea_gate`` (R-4128-4's broad technical idea gate): close within 3% of
  the prior 20 session high, that high over the low at most 18% wide, and
  a positive 20 session return against SPY. It feeds the ``near_pivot``
  watch status.
- ``above_ema200``: the close over its 200 day EMA (R-3233-1; the setups'
  trend gate enforces it).
- ``basics_2776``: the supplementary basics of R-2776-1 (price at least
  $10, 50 day dollar volume at least $15m), reported only.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any, cast

import numpy as np
import pandas as pd

from stonks.strategies._common import LakeBarCaches
from stonks.strategies.examples._swing_data import (
    Spec,
    align,
    bar_cache,
    base_lake,
    daily_bars,
    decision_day,
    reach,
    warn_once,
)
from stonks.strategies.examples._swing_types import Eligibility, GateResult

__all__ = [
    "BLOCK_UNAVAILABLE",
    "EU_VENUES",
    "OTC_EXCHANGES",
    "eligibility",
    "eligible_series",
    "index_first",
    "index_union",
    "profiles",
    "universe_classic_values",
    "universe_params",
]

OTC_EXCHANGES = frozenset(
    {"OTC", "OTCMKTS", "PINK", "OTCQB", "OTCQX", "OTCGREY", "OTCBB", "OTCCE", "OTCM", "XOTC"}
)
#: The five European venues the owner scans (suffix -> threshold currency).
EU_VENUES: Mapping[str, str] = {
    "LSE": "GBP",
    "AS": "EUR",
    "XETRA": "EUR",
    "F": "EUR",
    "PA": "EUR",
    "MI": "EUR",
}
#: Other European suffixes: listed, but outside the scan (R-1160-1).
EU_OTHER = frozenset(
    {
        "SW",
        "MC",
        "ST",
        "CO",
        "HE",
        "OL",
        "BR",
        "LS",
        "VI",
        "IR",
        "WAR",
        "BE",
        "DU",
        "HM",
        "HA",
        "MU",
        "STU",
        "LU",
        "IC",
        "AT",
    }
)
EU_TURNOVER = {"GBP": 2.5e6, "EUR": 3.0e6}
#: Hard checks whose missing data blocks an entry (module doc).
BLOCK_UNAVAILABLE = frozenset({"price", "volume", "dollar_volume", "eu_turnover", "security_type"})
_INDEX_ID = "sp500"
_BARS = 260

SPEC = Spec(
    (
        "universe_gates",
        "bool",
        True,
        False,
        None,
        "Exclude OTC, thin, sub-$5, non-common and inherited-history names.",
    ),
    (
        "index_first",
        "bool",
        True,
        False,
        None,
        "Admit a non-index name for a setup only when no index member qualifies "
        "for it that day (R-326-1, R-328-1).",
    ),
    (
        "index_first_universes",
        "categorical",
        "sp500,nasdaq100,dow_jones_industrial,russell2000",
        "sp500,nasdaq100,dow_jones_industrial,russell2000",
        None,
        "Stored index universes whose union comes first.",
    ),
    ("min_price", "float", 5.0, 5.0, (1.0, 50.0), "Least close for a US name."),
    (
        "min_avg_volume",
        "float",
        100_000.0,
        100_000.0,
        (0.0, 5_000_000.0),
        "Least 20 session mean volume (shares).",
    ),
    (
        "min_dollar_volume",
        "float",
        3_000_000.0,
        3_000_000.0,
        (0.0, 100_000_000.0),
        "Least 20 session mean dollar turnover.",
    ),
)


def universe_params() -> list[Any]:
    return SPEC.list()


def universe_classic_values() -> dict[str, Any]:
    return SPEC.classic_values()


def _suffix(ticker: str) -> str:
    return ticker.rsplit(".", 1)[1].upper() if "." in ticker else ""


def _profiles(lake: Any, tickers: Sequence[str]) -> dict[str, dict[str, Any]]:
    """Static profile fields (no time stamp) of ``tickers``."""
    inner = base_lake(lake)
    reader = getattr(inner, "sql", None)
    if not callable(reader) or not tickers:
        return {}
    try:
        frame = reader(
            "SELECT id, exchange, security_type, currency, ipo_date, updated_at FROM instruments"
            " WHERE id = ANY(?)",
            [list(tickers)],
        )
    except Exception as exc:
        warn_once("profiles_failed", error=str(exc))
        return {}
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(frame, pd.DataFrame):
        return out
    for row in frame.to_dict("records"):
        out[str(row["id"])] = row
    return out


def index_union(lake: Any, as_of: Any, params: Mapping[str, Any]) -> set[str] | None:
    """The union of the ``index_first_universes`` members on the decision
    day (point in time: the stored membership spans), or ``None`` when the
    lake holds none of them."""
    reader = getattr(lake, "members_as_of", None)
    if not callable(reader):
        return None
    ids = [s.strip() for s in str(SPEC.get(params, "index_first_universes")).split(",")]
    out: set[str] = set()
    for index_id in filter(None, ids):
        try:
            got = reader(index_id, decision_day(as_of))
        except Exception as exc:
            warn_once("index_union_failed", error=str(exc))
            continue
        out |= {str(t) for t in cast(list[str], got or [])}
    return out or None


def index_first(entries: Mapping[str, str], members: set[str] | None) -> tuple[set[str], set[str]]:
    """``(kept, dropped)`` of today's ``{ticker: setup}`` entries under the
    index-first rule (R-326-1, R-328-1): for each setup, when any index
    member qualifies, the non-members wait. Without membership data the
    rule cannot apply and every entry is kept."""
    if members is None:
        return set(entries), set()
    covered = {setup for t, setup in entries.items() if t in members}
    dropped = {t for t, setup in entries.items() if setup in covered and t not in members}
    return set(entries) - dropped, dropped


def profiles(lake: Any, tickers: Sequence[str]) -> dict[str, dict[str, Any]]:
    """The static profile fields of ``tickers`` (one read)."""
    return _profiles(lake, tickers)


def _known(profile: Mapping[str, Any] | None, day: Any) -> bool:
    """Whether the profile row was written by ``day`` (its exchange is then
    a fact known at the decision, P12)."""
    stamp = (profile or {}).get("updated_at")
    if stamp is None or pd.isna(stamp):
        return False
    return bool(np.datetime64(str(stamp)[:10], "D") <= np.datetime64(str(day)[:10], "D"))


def _otc_check(profile: Mapping[str, Any] | None, day: Any) -> GateResult:
    exchange = str((profile or {}).get("exchange") or "").upper()
    if not exchange:
        return GateResult("unavailable", note="no exchange in the profile")
    if not _known(profile, day):
        return GateResult("unavailable", exchange, "exchange not known on the day")
    bad = exchange in OTC_EXCHANGES or "OTC" in exchange or "PINK" in exchange
    return GateResult("fail" if bad else "pass", exchange)


def _blocks(checks: Mapping[str, GateResult]) -> bool:
    return any(
        c.state == "fail" or (c.state == "unavailable" and k in BLOCK_UNAVAILABLE)
        for k, c in checks.items()
    )


def prior_mean(values: np.ndarray, window: int) -> np.ndarray:
    """The mean of the ``window`` values before each position (NaN until
    there are ``window`` of them, or when one is NaN): pandas'
    ``shift(1).rolling(window).mean()`` without its per-call cost."""
    x = np.asarray(values, dtype=float)
    out = np.full(len(x), np.nan)
    if len(x) > window:
        out[window:] = np.lib.stride_tricks.sliding_window_view(x[:-1], window).mean(axis=1)
    return out


def eligible_series(
    ticker: str, bars: Any, profile: Mapping[str, Any] | None, params: Mapping[str, Any]
) -> np.ndarray | None:
    """Per bar of ``bars`` (a window of completed daily bars), whether a new
    entry on that bar passes the universe gates, with the same checks as
    :func:`eligibility` on that bar's day. ``None`` for a listing outside
    the US (its turnover needs the day's FX rate: use :func:`eligibility`)."""
    if _suffix(ticker) not in ("US", ""):
        return None
    close = np.asarray(bars.close, dtype=float)
    vol = np.asarray(bars.volume, dtype=float)
    n = len(close)
    ok = np.ones(n, dtype=bool)
    sec = (profile or {}).get("security_type")
    if not sec or str(sec) not in ("common_stock", "adr"):
        return np.zeros(n, dtype=bool)  # a fund, or unknown: evidence incomplete
    floor = max(float(SPEC.get(params, "min_price")), 1.0)
    with np.errstate(invalid="ignore"):
        ok &= close >= floor
        mv = prior_mean(vol, 20)
        mdv = prior_mean(close * vol, 20)
        ok &= mv >= float(SPEC.get(params, "min_avg_volume"))
        ok &= mdv >= float(SPEC.get(params, "min_dollar_volume"))
    stamps = np.asarray(bars.stamps).astype("datetime64[D]")
    exchange = str((profile or {}).get("exchange") or "").upper()
    if exchange and (exchange in OTC_EXCHANGES or "OTC" in exchange or "PINK" in exchange):
        stamp = (profile or {}).get("updated_at")
        if stamp is not None and not pd.isna(stamp):
            known_from = np.datetime64(str(stamp)[:10], "D")
            ok &= stamps < known_from
    ipo = (profile or {}).get("ipo_date")
    if ipo is not None and not pd.isna(ipo):
        listed = np.datetime64(pd.Timestamp(ipo).isoformat()[:10], "D")
        before = np.cumsum(stamps < listed)
        # bars of the last 252 before each bar that predate the listing
        lag = np.concatenate([np.zeros(252, dtype=before.dtype), before[:-252]])[:n]
        inside = before - lag
        start = np.concatenate([np.full(251, stamps[0]), stamps[: max(n - 251, 0)]])[:n]
        ok &= ~((inside > 5) & (listed > start))
    return ok


def _fx(lake: Any, base: str, quote: str, as_of: Any) -> float | None:
    """``quote`` per ``base``, the last rate observed on or before the
    decision day (either direction stored)."""
    reader = getattr(base_lake(lake), "get_fx_rates", None)
    if not callable(reader):
        return None
    try:
        frame = reader([base, quote], end=decision_day(as_of))
    except Exception as exc:
        warn_once("fx_failed", error=str(exc))
        return None
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return None
    for b, q, invert in ((base, quote, False), (quote, base, True)):
        pick = (frame["base_currency"] == b) & (frame["quote_currency"] == q)
        rows = cast(pd.DataFrame, frame.loc[pick.to_numpy()])
        if not rows.empty:
            rate = float(rows["rate"].iloc[-1])
            if rate > 0 and math.isfinite(rate):
                return 1.0 / rate if invert else rate
    return None


def _members(lake: Any, as_of: Any) -> set[str] | None:
    reader = getattr(lake, "members_as_of", None)
    if not callable(reader):
        return None
    try:
        got = reader(_INDEX_ID, decision_day(as_of))
    except Exception as exc:
        warn_once("members_failed", error=str(exc))
        return None
    return {str(t) for t in cast(list[str], got)} if got else None


def _renamed(lake: Any, as_of: Any) -> set[str]:
    """New symbols of renames inside the last year, known at the decision."""
    out: set[str] = set()
    day = decision_day(as_of)
    start = day - timedelta(days=366)
    try:
        from stonks.universes.symbol_changes import US_SYMBOL_CHANGES

        out |= {new for _old, new, when in US_SYMBOL_CHANGES if start <= when <= day}
    except Exception:  # pragma: no cover - the seed is part of the package
        pass
    reader = getattr(base_lake(lake), "get_symbol_changes", None)
    if callable(reader):
        try:
            frame = reader()
        except Exception as exc:
            warn_once("symbol_changes_failed", error=str(exc))
            frame = None
        if isinstance(frame, pd.DataFrame) and not frame.empty:
            known = pd.to_datetime(frame["known_at"]) <= pd.Timestamp(reach(lake, as_of))
            to = pd.to_datetime(frame["valid_to"])
            keep = known & (to >= pd.Timestamp(start)) & (to <= pd.Timestamp(day))
            out |= {str(s) for s in frame.loc[keep.to_numpy(), "new_symbol"]}
    return {s if "." in s else f"{s}.US" for s in out}


def _mean_before(values: np.ndarray, n: int) -> float | None:
    if len(values) < n + 1:
        return None
    window = values[-1 - n : -1]
    if not np.isfinite(window).all():
        return None
    return float(window.mean())


def _check_one(
    ticker: str,
    bars: Any,
    profile: Mapping[str, Any] | None,
    p: Mapping[str, Any],
    lake: Any,
    as_of: Any,
) -> dict[str, GateResult]:
    checks: dict[str, GateResult] = {}
    suffix = _suffix(ticker)
    checks["otc"] = _otc_check(profile, decision_day(as_of))
    sec = (profile or {}).get("security_type")
    if not sec:
        checks["security_type"] = GateResult("unavailable")
    else:
        ok = str(sec) in ("common_stock", "adr")
        checks["security_type"] = GateResult("pass" if ok else "fail", sec)
    if bars is None:
        return checks
    close = np.asarray(bars.close, dtype=float)
    vol = np.asarray(bars.volume, dtype=float)
    last = float(close[-1])
    us = suffix in ("US", "")
    if us:
        floor = max(float(SPEC.get(p, "min_price")), 1.0)
        checks["price"] = GateResult("pass" if last >= floor else "fail", last)
        mv = _mean_before(vol, 20)
        mdv = _mean_before(close * vol, 20)
        for key, value, least in (
            ("volume", mv, float(SPEC.get(p, "min_avg_volume"))),
            ("dollar_volume", mdv, float(SPEC.get(p, "min_dollar_volume"))),
        ):
            checks[key] = (
                GateResult("unavailable")
                if value is None
                else GateResult("pass" if value >= least else "fail", value)
            )
    elif suffix in EU_OTHER:
        checks["venue"] = GateResult("fail", suffix, "outside the five European venues")
    elif suffix in EU_VENUES:
        checks["venue"] = GateResult("pass", suffix)
        want = EU_VENUES[suffix]
        turnover = _mean_before(close * vol, 20)
        cur = str((profile or {}).get("currency") or "").upper()
        if cur == "GBX":
            turnover = None if turnover is None else turnover / 100.0
            cur = "GBP"
        if turnover is None or not cur:
            checks["eu_turnover"] = GateResult("unavailable")
        else:
            rate = 1.0 if cur == want else _fx(lake, cur, want, as_of)
            if rate is None:
                checks["eu_turnover"] = GateResult("unavailable", note=f"no {cur}{want} rate")
            else:
                value = turnover * rate
                ok = value >= EU_TURNOVER[want]
                checks["eu_turnover"] = GateResult("pass" if ok else "fail", value, want)
    ipo = (profile or {}).get("ipo_date")
    if ipo is not None and not pd.isna(ipo):
        listed = np.datetime64(pd.Timestamp(ipo).isoformat()[:10], "D")
        days = bars.stamps[-252:].astype("datetime64[D]")
        before = int((days < listed).sum())
        inherited = before > 5 and listed > days[0]
        checks["history"] = GateResult(
            "fail" if inherited else "pass",
            before,
            "inherited history before the listing" if inherited else "",
        )
    else:
        checks["history"] = GateResult("unavailable")
    return checks


def _evidence(bars: Any, index_close: np.ndarray | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if bars is None or len(bars) < 22:
        return out
    c = np.asarray(bars.close, dtype=float)
    hi20 = float(np.max(bars.high[-21:-1]))
    lo20 = float(np.min(bars.low[-21:-1]))
    near = hi20 > 0 and abs(c[-1] / hi20 - 1.0) <= 0.03
    width = lo20 > 0 and hi20 / lo20 - 1.0 <= 0.18
    rs: bool | None = None
    if index_close is not None and len(index_close) > 20:
        a, b = index_close[-21], index_close[-1]
        if math.isfinite(a) and math.isfinite(b) and a > 0 and c[-21] > 0:
            rs = bool(c[-1] / c[-21] > b / a)
    out["idea_gate"] = bool(near and width and rs) if rs is not None else None
    if len(c) >= 200:
        ema = pd.Series(c).ewm(span=200, adjust=False).mean().to_numpy()
        out["above_ema200"] = bool(c[-1] > ema[-1])
    if len(c) >= 51:
        dv50 = float(np.mean(c[-51:-1] * bars.volume[-51:-1]))
        out["basics_2776"] = bool(c[-1] >= 10.0 and dv50 >= 15e6)
    return out


def eligibility(
    lake: Any,
    tickers: Sequence[str],
    as_of: Any,
    params: Mapping[str, Any],
    bar_caches: LakeBarCaches | None = None,
) -> dict[str, Eligibility]:
    """``{ticker: Eligibility}`` at a decision on ``as_of`` (module doc).
    With ``universe_gates`` off every ticker is ``ok`` with no checks.
    Never raises."""
    names = list(dict.fromkeys(tickers))
    gates = bool(SPEC.get(params, "universe_gates"))
    out: dict[str, Eligibility] = {}
    try:
        cache = bar_cache(lake, bar_caches)
        index = str(params.get("index_ticker", "SPY.US"))
        index_bars = daily_bars(cache, index, as_of, _BARS) if index else None
        members = _members(lake, as_of)
        profiles = _profiles(lake, names) if gates else {}
        renamed = _renamed(lake, as_of) if gates else set()
        for t in names:
            bars = daily_bars(cache, t, as_of, _BARS)
            idx = (
                align(index_bars, bars.stamps)
                if bars is not None and index_bars is not None
                else None
            )
            ev = _evidence(bars, idx)
            ev["index_member"] = None if members is None else t in members
            if not gates:
                out[t] = Eligibility(ok=True, checks={}, evidence=ev)
                continue
            checks = _check_one(t, bars, profiles.get(t), params, lake, as_of)
            if t in renamed:
                ev["renamed_in_window"] = True
            ok = not _blocks(checks)
            if ok is False and not any(c.state == "fail" for c in checks.values()):
                ev["status"] = "evidence incomplete"
            out[t] = Eligibility(ok=ok, checks=checks, evidence=ev)
    except Exception as exc:
        warn_once("eligibility_failed", error=str(exc))
        for t in names:
            # an unreadable lake earns no pass either (R-1330-1)
            out.setdefault(
                t, Eligibility(ok=False, checks={}, evidence={"status": "evidence incomplete"})
            )
    return out
