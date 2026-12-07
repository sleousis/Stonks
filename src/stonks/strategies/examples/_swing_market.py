"""Market state of the ``investments_swing`` playbook engine: the regime,
an exposure layer and VIX stress (docs/strategies/investments-swing.md,
design section 4.3).

:func:`market_state` returns a :class:`MarketState` whose
``family_mult`` scales the risk of new entries per setup family.

- **Classic** (``regime_layer`` off, ``vix_mode=level``): exactly
  :func:`~stonks.strategies.examples._swing_context.market_regime`, today's
  three regimes, with a VIX close over ``vix_stress`` halving both
  multipliers.
- **Exposure layer** (``regime_layer``, R-8-1, R-16-1, R-108-1, R-2995-1).
  Each session of a short window gets evidence items, each constructive
  (1), neutral (0.5), adverse (0) or unavailable (left out, R-3033-1: no
  invented score):

  - ``index_sma200``: the index above its 200 session SMA (R-108-1);
  - ``index_ema``: SPY above a rising EMA21 with EMA8 over EMA21
    (R-3232-1);
  - ``breadth`` (the 40%/60% bands of ``breadth_low`` / ``breadth_high``)
    and ``breadth_trend`` (its 10 session change) (R-108-1, R-115-1);
  - ``nh_nl``: 52 week new highs minus new lows of the universe as a
    rolling five session sum (R-2995-1);
  - ``leaders``: the share of the top 63 session return decile above its
    EMA21, "leaders holding" (R-8-1, R-16-1, R-1764-1);
  - ``failed_breakouts``: the share of the universe's 20 session closing
    high breakouts in the last 20 sessions that closed back under the
    level within 5 (R-8-1, R-16-1);
  - ``width``: RSP over SPY, its 20 session change (R-319-1);
  - ``nasdaq``: QQQ above a rising EMA21 with SMA10 over EMA21 (R-2777-1;
    QQQ stands in for the Composite, which has no bars);
  - ``vix``: level and trend (R-1022-1);
  - ``cross_market``: TLT and HYG above, UUP under their SMA50 read as
    supportive, adverse or mixed (R-3033-1, R-16-1 rates, dollar, credit).
    GLD is reported only.

  The score is the mean of the available items (equal weights, an
  assumption). The exposure level is the score rounded to a
  ``ramp_step`` grid. It falls
  at once to the score's level and rises one step only after the score
  held at or above the next level for ``ramp_sessions`` sessions
  (R-16-1: gradual restore once the improvement is confirmed). The ramp
  runs over the last ``60 + ramp_sessions`` sessions from one read per
  day, so it needs no state. With no item available the layer is neutral
  (exposure 1): missing data never cuts risk by itself.
- **VIX trend** (``vix_mode=trend``, R-1022-1, R-1023-1): 30 is reported
  only. Rising stress, a VIX close over ``vix_elevated`` and higher than
  ``vix_trend_bars`` sessions ago, multiplies every family by
  ``stress_mult``. Its default 1 cuts nothing: the source asks to consider
  lower risk within the existing budget and not to invent fixed
  percentages (R-1023-1), and the VIX item already lowers the exposure
  ramp. A value under 1 is an assumption the owner can set.

The regime never overrides a stop (R-8-2 is in the replay): these
multipliers size new entries only. Family multipliers: the classic table
(uptrend 1 / 1, mixed 0.5 / 1, correction 0 / 0.5 for breakout-like /
rebound-like families) times the exposure level times the stress
multiplier. ``rebound`` and ``reversal`` are rebound-like (an assumption:
both are counter-trend entries).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

from stonks.features.swing_flow import breadth_above
from stonks.strategies._common import LakeBarCaches
from stonks.strategies.examples._swing_context import Regime, market_regime
from stonks.strategies.examples._swing_data import (
    Spec,
    bar_cache,
    closes_matrix,
    daily_bars,
    warn_once,
)
from stonks.strategies.examples._swing_types import MarketState

__all__ = [
    "CROSS_MARKET",
    "FAMILIES",
    "NASDAQ_TICKER",
    "REBOUND_LIKE",
    "WIDTH_TICKER",
    "exposure_ramp",
    "market_classic_values",
    "market_params",
    "market_state",
]

FAMILIES: tuple[str, ...] = (
    "breakout",
    "retest",
    "rebound",
    "trend",
    "pullback",
    "reversal",
    "event",
)
REBOUND_LIKE = frozenset({"rebound", "reversal"})

WIDTH_TICKER = "RSP.US"
NASDAQ_TICKER = "QQQ.US"
#: Rates (TLT), dollar (UUP), credit (HYG) and gold (GLD, reported only).
CROSS_MARKET: tuple[str, ...] = ("TLT.US", "UUP.US", "HYG.US", "GLD.US")

#: Sessions of evidence behind the ramp, before ``ramp_sessions``.
_RAMP_WARM = 60
#: Closes read behind the window: the 252 session high and low.
_HISTORY = 260

SPEC = Spec(
    (
        "regime_layer",
        "bool",
        True,
        False,
        None,
        "Exposure layer: evidence score, falls at once, restores gradually.",
    ),
    ("ramp_step", "float", 0.25, 0.25, (0.1, 0.5), "Exposure grid step."),
    (
        "ramp_sessions",
        "int",
        5,
        5,
        (1, 20),
        "Sessions the score must hold before exposure rises one step.",
    ),
    (
        "vix_mode",
        "categorical",
        "trend",
        "level",
        ["trend", "level"],
        "trend: rising VIX stress scales risk; level: a close over vix_stress halves it.",
    ),
    ("vix_elevated", "float", 20.0, 20.0, (10.0, 40.0), "VIX zone edge for elevated stress."),
    ("vix_trend_bars", "int", 5, 5, (2, 20), "Sessions for the VIX trend."),
    (
        "stress_mult",
        "float",
        1.0,
        0.5,
        (0.0, 1.0),
        "Risk multiplier under rising VIX stress; 1 (the default) cuts nothing: the "
        "source invents no fixed cut, and the VIX item already lowers exposure.",
    ),
    (
        "cross_market",
        "bool",
        True,
        False,
        None,
        "Read rates, dollar and credit ETFs as exposure evidence.",
    ),
)


def market_params() -> list[Any]:
    return SPEC.list()


def market_classic_values() -> dict[str, Any]:
    return SPEC.classic_values()


# ---- helpers -------------------------------------------------------------------------


def _ema(values: np.ndarray, span: int) -> np.ndarray:
    return np.asarray(
        pd.Series(values).ewm(span=span, adjust=False, ignore_na=True).mean(), dtype=float
    )


def _sma(values: np.ndarray, n: int) -> np.ndarray:
    return np.asarray(pd.Series(values).rolling(n, min_periods=n).mean(), dtype=float)


def _tri(good: np.ndarray, bad: np.ndarray, known: np.ndarray) -> np.ndarray:
    """1 where ``good``, 0 where ``bad``, 0.5 otherwise; NaN where not
    ``known``."""
    out = np.where(good, 1.0, np.where(bad, 0.0, 0.5))
    return np.where(known, out, np.nan)


def _tail(values: np.ndarray, w: int) -> np.ndarray:
    out = np.full(w, np.nan)
    take = values[-w:]
    out[w - len(take) :] = take
    return out


def _closes(cache: Any, ticker: str, as_of: Any, n: int) -> np.ndarray | None:
    bars = daily_bars(cache, ticker, as_of, n)
    if bars is None or len(bars) < 2:
        return None
    return np.asarray(bars.close, dtype=float)


def _trend_item(closes: np.ndarray | None, w: int, *, fast_sma: bool) -> np.ndarray:
    """Above a rising EMA21 with the fast average (EMA8, or SMA10 when
    ``fast_sma``) over EMA21: constructive; below both: adverse."""
    if closes is None or len(closes) < 30:
        return np.full(w, np.nan)
    e21 = _ema(closes, 21)
    fast = _sma(closes, 10) if fast_sma else _ema(closes, 8)
    rising = e21 > np.concatenate([np.full(5, np.nan), e21[:-5]])
    good = (closes > e21) & rising & (fast > e21)
    bad = (closes < e21) & (fast < e21)
    known = np.isfinite(fast) & np.isfinite(e21)
    known[:21] = False
    return _tail(_tri(good, bad, known), w)


def _matrix_items(m: np.ndarray, w: int, breadth_low: float, breadth_high: float) -> dict:
    """Breadth, its trend, NH-NL, leaders and failed breakouts per session
    of the last ``w``, from a names x sessions close matrix."""
    nan = np.full(w, np.nan)
    if m.size == 0 or m.shape[0] == 0:
        return {
            k: nan.copy()
            for k in ("breadth", "breadth_trend", "nh_nl", "leaders", "failed_breakouts")
        }
    out: dict[str, np.ndarray] = {}
    raw: dict[str, np.ndarray] = {}
    b = breadth_above(m, ema=50)
    known = np.isfinite(b)
    out["breadth"] = _tail(_tri(b >= breadth_high, b < breadth_low, known), w)
    raw["breadth"] = _tail(b, w)
    change = b - np.concatenate([np.full(10, np.nan), b[:-10]])
    out["breadth_trend"] = _tail(_tri(change > 0, change < 0, np.isfinite(change)), w)

    frame = pd.DataFrame(m.T)  # sessions x names
    hi = frame.rolling(252, min_periods=252).max().to_numpy().T
    lo = frame.rolling(252, min_periods=252).min().to_numpy().T
    with np.errstate(invalid="ignore"):
        counted = np.isfinite(hi).sum(axis=0)
        net = (m >= hi).sum(axis=0) - (m <= lo).sum(axis=0)
    net = np.where(counted > 0, net, np.nan).astype(float)
    nhnl5 = np.asarray(pd.Series(net).rolling(5, min_periods=5).sum(), dtype=float)
    out["nh_nl"] = _tail(_tri(nhnl5 > 0, nhnl5 < 0, np.isfinite(nhnl5)), w)
    raw["nh_nl_5d"] = _tail(nhnl5, w)

    ema21 = frame.ewm(span=21, adjust=False, ignore_na=True).mean().to_numpy().T
    with np.errstate(invalid="ignore", divide="ignore"):
        prior = np.concatenate([np.full((m.shape[0], 63), np.nan), m[:, :-63]], axis=1)
        ret63 = m / prior - 1.0
        top_cut = np.full(m.shape[1], np.nan)
        enough = np.isfinite(ret63).sum(axis=0) >= 10
        if enough.any():
            top_cut[enough] = np.nanquantile(ret63[:, enough], 0.9, axis=0)
        top = np.isfinite(ret63) & (ret63 >= top_cut)
        holding = (top & (m > ema21)).sum(axis=0) / np.maximum(top.sum(axis=0), 1)
    share = np.where(enough & (top.sum(axis=0) > 0), holding, np.nan)
    out["leaders"] = _tail(_tri(share >= 0.6, share < 0.4, np.isfinite(share)), w)
    raw["leaders"] = _tail(share, w)

    # failed breakouts: a close above the prior 20 closes' high at bar j
    # that closes back under that level within 5 sessions
    level = frame.shift(1).rolling(20, min_periods=20).max().to_numpy().T
    with np.errstate(invalid="ignore"):
        brk = np.isfinite(level) & (m > level)
        ahead = frame.rolling(5, min_periods=5).min().shift(-5).to_numpy().T
        failed = brk & np.isfinite(ahead) & (ahead < level)
    n_cols = m.shape[1]
    nb = brk.sum(axis=0).astype(float)
    nf = failed.sum(axis=0).astype(float)
    cb = np.concatenate([[0.0], np.cumsum(nb)])
    cf = np.concatenate([[0.0], np.cumsum(nf)])
    rate = np.full(n_cols, np.nan)
    for t in range(n_cols):
        # breakouts in [t-20, t-5]: their 5 session check closed by t
        lo_j, hi_j = t - 20, t - 5
        if lo_j < 0:
            continue
        total = cb[hi_j + 1] - cb[lo_j]
        if total > 0:
            rate[t] = (cf[hi_j + 1] - cf[lo_j]) / total
    out["failed_breakouts"] = _tail(_tri(rate <= 0.4, rate >= 0.6, np.isfinite(rate)), w)
    raw["failed_breakouts"] = _tail(rate, w)
    out["_raw"] = raw  # type: ignore[assignment]
    return out


def _cross_item(series: Mapping[str, np.ndarray | None], w: int) -> tuple[np.ndarray, dict]:
    """Supportive (1), mixed (0.5) or adverse (0) per session from TLT and
    HYG above, and UUP under, their SMA50."""
    votes: list[np.ndarray] = []
    detail: dict[str, Any] = {}
    for ticker, good_above in (("TLT.US", True), ("UUP.US", False), ("HYG.US", True)):
        c = series.get(ticker)
        if c is None or len(c) < 51:
            detail[ticker] = "unavailable"
            continue
        s50 = _sma(c, 50)
        above = c > s50
        vote = np.where(np.isfinite(s50), np.where(above == good_above, 1.0, 0.0), np.nan)
        votes.append(_tail(vote, w))
        detail[ticker] = "supportive" if vote[-1] == 1.0 else "adverse"
    gld = series.get("GLD.US")
    if gld is not None and len(gld) >= 51:
        detail["GLD.US"] = "above_sma50" if gld[-1] > _sma(gld, 50)[-1] else "below_sma50"
    if not votes:
        return np.full(w, np.nan), detail
    with np.errstate(invalid="ignore"):
        frac = np.nanmean(np.vstack(votes), axis=0)
    item = _tri(frac >= 2 / 3, frac <= 1 / 3, np.isfinite(frac))
    return item, detail


def _label(value: float) -> str:
    if not math.isfinite(value):
        return "unavailable"
    return "constructive" if value == 1.0 else ("adverse" if value == 0.0 else "neutral")


def exposure_ramp(score: np.ndarray, step: float, sessions: int) -> np.ndarray:
    """The exposure level per session (R-16-1). ``score`` is the evidence
    score per session (NaN: no evidence, read as 1). The level of a score
    is the nearest point of the ``step`` grid. Exposure falls at once to a lower
    level and rises one step after the level stayed at or above the next
    step for ``sessions`` sessions in a row."""
    out = np.empty(len(score))
    if len(score) == 0:
        return out
    step = float(step)

    def level(x: float) -> float:
        if not math.isfinite(x):
            return 1.0
        return min(1.0, max(0.0, round(x / step) * step))

    cur = level(float(score[0]))
    run = 0
    for i, x in enumerate(score):
        lv = level(float(x))
        if lv < cur:
            cur, run = lv, 0
        elif lv >= cur + step - 1e-9:
            run += 1
            if run >= sessions:
                cur, run = min(1.0, cur + step), 0
        else:
            run = 0
        out[i] = cur
    return out


# ---- the state ----------------------------------------------------------------------


def _classic_regime(
    lake: Any, universe: Sequence[str], as_of: Any, p: Mapping[str, Any], vix: str, bc: Any
) -> Regime:
    return market_regime(
        lake,
        as_of,
        list(universe),
        index_ticker=str(p.get("index_ticker", "SPY.US")),
        vix_ticker=vix,
        breadth_low=float(p.get("breadth_low", 0.40)),
        breadth_high=float(p.get("breadth_high", 0.60)),
        vix_stress=float(p.get("vix_stress", 30.0)),
        bar_caches=bc,
    )


def market_state(
    lake: Any,
    universe: Sequence[str],
    as_of: Any,
    params: Mapping[str, Any],
    bar_caches: LakeBarCaches | None = None,
) -> MarketState:
    """The market state at a decision on ``as_of`` (module doc). Never
    raises: a missing series makes its item unavailable."""
    layer = bool(SPEC.get(params, "regime_layer"))
    vix_mode = str(SPEC.get(params, "vix_mode"))
    vix_ticker = str(params.get("vix_ticker", "VIX.INDX"))
    regime = _classic_regime(
        lake, universe, as_of, params, vix_ticker if vix_mode == "level" else "", bar_caches
    )
    evidence: dict[str, Any] = {
        "breadth": regime.breadth,
        "index_above_200": regime.index_above_200,
    }
    stress = 1.0
    exposure = 1.0
    if vix_mode != "level" or layer:
        try:
            exposure, stress, more = _layer(lake, universe, as_of, params, bar_caches, layer)
            evidence.update(more)
        except Exception as exc:  # fail soft: neutral exposure, no stress
            warn_once("market_layer_failed", error=str(exc))
    if vix_mode == "level":
        evidence["vix"] = regime.vix
    mult: dict[str, float] = {}
    for family in FAMILIES:
        base = regime.rebound_mult if family in REBOUND_LIKE else regime.breakout_mult
        mult[family] = max(0.0, base * exposure * stress)
    return MarketState(regime=regime.name, exposure=exposure, family_mult=mult, evidence=evidence)


def _layer(
    lake: Any,
    universe: Sequence[str],
    as_of: Any,
    p: Mapping[str, Any],
    bar_caches: LakeBarCaches | None,
    layer: bool,
) -> tuple[float, float, dict[str, Any]]:
    """``(exposure, stress multiplier, evidence)``."""
    cache = bar_cache(lake, bar_caches)
    ramp_sessions = int(SPEC.get(p, "ramp_sessions"))
    w = _RAMP_WARM + ramp_sessions
    n = w + _HISTORY
    vix_ticker = str(p.get("vix_ticker", "VIX.INDX"))
    elevated = float(SPEC.get(p, "vix_elevated"))
    k = int(SPEC.get(p, "vix_trend_bars"))
    evidence: dict[str, Any] = {}

    vix = _closes(cache, vix_ticker, as_of, w + k + 1) if vix_ticker else None
    stress = 1.0
    vix_item = np.full(w, np.nan)
    if vix is not None and len(vix) > k:
        prior = np.concatenate([np.full(k, np.nan), vix[:-k]])
        rising = vix > prior
        high = vix > elevated
        good = ~high
        bad = (high & rising) | (vix > 40.0)
        vix_item = _tail(_tri(good, bad, np.isfinite(prior)), w)
        evidence["vix"] = float(vix[-1])
        evidence["vix_rising"] = bool(rising[-1])
        evidence["vix_zone"] = (
            "low"
            if vix[-1] < 15
            else "ordinary"
            if vix[-1] <= 20
            else "elevated"
            if vix[-1] <= 40
            else "extreme"
        )
        evidence["vix_over_30"] = bool(vix[-1] > 30.0)  # reported only (R-1022-1)
        if str(SPEC.get(p, "vix_mode")) == "trend" and bool(high[-1] and rising[-1]):
            stress = float(SPEC.get(p, "stress_mult"))
            evidence["vix_stress"] = True
    evidence.setdefault("vix_stress", False)

    if not layer:
        return 1.0, stress, evidence

    index = str(p.get("index_ticker", "SPY.US"))
    spy = _closes(cache, index, as_of, n) if index else None
    items: dict[str, np.ndarray] = {}
    if spy is not None and len(spy) >= 200:
        s200 = _sma(spy, 200)
        items["index_sma200"] = _tail(_tri(spy > s200, spy < s200, np.isfinite(s200)), w)
    else:
        items["index_sma200"] = np.full(w, np.nan)
    items["index_ema"] = _trend_item(spy, w, fast_sma=False)

    matrix = closes_matrix(cache, universe, as_of, n, min_bars=50)
    got = _matrix_items(
        matrix.closes, w, float(p.get("breadth_low", 0.40)), float(p.get("breadth_high", 0.60))
    )
    raw = got.pop("_raw", {})
    items.update(got)
    evidence["universe_names"] = len(matrix.names)
    for key, series in dict(raw).items():
        value = float(series[-1])
        evidence[f"{key}_value"] = value if math.isfinite(value) else None

    rsp = _closes(cache, WIDTH_TICKER, as_of, w + 21)
    if rsp is not None and spy is not None and len(rsp) > 20 and len(spy) > 20:
        m = min(len(rsp), len(spy))
        ratio = rsp[-m:] / spy[-m:]
        chg = ratio - np.concatenate([np.full(20, np.nan), ratio[:-20]])
        items["width"] = _tail(_tri(chg >= 0, chg < 0, np.isfinite(chg)), w)
    else:
        items["width"] = np.full(w, np.nan)
    items["nasdaq"] = _trend_item(_closes(cache, NASDAQ_TICKER, as_of, w + 60), w, fast_sma=True)
    items["vix"] = vix_item
    if bool(SPEC.get(p, "cross_market")):
        series = {t: _closes(cache, t, as_of, w + 60) for t in CROSS_MARKET}
        items["cross_market"], detail = _cross_item(series, w)
        evidence["cross_market_detail"] = detail
        evidence["cross_market"] = {1.0: "supportive", 0.0: "adverse", 0.5: "mixed"}.get(
            float(items["cross_market"][-1]), "unavailable"
        )

    stack = np.vstack(list(items.values()))
    with np.errstate(invalid="ignore"), _quiet():
        score = np.nanmean(stack, axis=0)
    exposure_series = exposure_ramp(
        score, float(SPEC.get(p, "ramp_step")), int(SPEC.get(p, "ramp_sessions"))
    )
    evidence["items"] = {k: _label(float(v[-1])) for k, v in items.items()}
    last = float(score[-1])
    evidence["score"] = last if math.isfinite(last) else None
    evidence["exposure"] = float(exposure_series[-1])
    return float(exposure_series[-1]), stress, evidence


class _quiet:
    """Silence numpy's "mean of empty slice" warning (an all-NaN column is
    a session with no evidence, read as neutral)."""

    def __enter__(self) -> None:
        import warnings

        self._cm = warnings.catch_warnings()
        self._cm.__enter__()
        warnings.simplefilter("ignore", category=RuntimeWarning)

    def __exit__(self, *exc: Any) -> None:
        self._cm.__exit__(*exc)
