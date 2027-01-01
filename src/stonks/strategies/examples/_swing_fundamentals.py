"""Business evidence of the ``investments_swing`` playbook engine
(docs/strategies/investments-swing.md, design section 4.3).

CAN SLIM strengthens prioritisation; it never silently excludes a swing
candidate (R-1623-1). Missing evidence is ``unavailable``, not a pass, and
adds nothing to the ranking (R-1330-1). Every read is point in time: a
statement counts from the day after its filing, in the version known at
the decision (P12), and a share count 45 days after its date.

Market cap, free cash flow, its yield and return on equity are the figures
of :class:`~stonks.strategies._fundamentals.FundamentalsReader`, the same a
rule or another strategy reads. The other sums follow its rules: four
quarters add up only when they are consecutive, a report whose period ended
more than ``DEFAULT_MAX_AGE_DAYS`` ago is not read, and share counts are
compared in today's shares, so a split is no dilution.

:func:`fundamentals` returns per ticker:

- ``checks``: the owner's five quick checks, "Revenue, Margins, Cash
  Flow, Cash vs Debt, Dilution" (R-2051-1, R-2055-1, R-2063-1), each a
  :class:`GateResult` on the trailing four quarters against the four
  before them: revenue up; operating margin up; operating cash flow
  positive and up; cash at least total debt; shares outstanding up at
  most 5% in a year (an assumption: the source sets no number).
- ``verdict``: the answer to "is the business getting stronger or
  weaker?": ``stronger`` with three or more checks passing, ``weaker``
  with three or more failing, ``mixed`` otherwise, ``unavailable`` with
  fewer than three checks known (R-2051-1, R-1154-1).
- ``canslim_c`` (R-1615-1, R-1616-1): the latest quarter's EPS and sales
  up at least 25% on the same quarter a year before. A prior EPS at or
  under zero is ``unavailable`` with a note (review raw EPS on a tiny or
  negative base). ``eps_accelerating`` when this quarter's growth beats
  the last one's (raises priority).
- ``canslim_a`` (R-1618-1): annual net income up at least 25% in each of
  the last three years (net income stands in for EPS; labelled so).
- ``earnings_quality`` (R-212-1, R-1920-1): trailing CFO over net income
  at least 1, only when net income is positive and material.
- ``runway`` (R-2061-1, R-1565-1, R-1548-1): for a small cap (market cap
  under $2bn, an assumption) that burns cash, months of cash at the
  recent burn against the days to the next report plus 90 (an assumed
  catalyst window). ``fail`` means watch-only; it blocks new entries when
  ``runway_gate`` is on. Insufficient inputs are ``unavailable``.
- ``ratios`` (report only, R-3255-1 to R-3263-1, R-3124-1, R-3249-1):
  ROCE, ROE, FCF, FCF minus SBC, FCF yield and the ROE band.
- ``value_screen`` (R-3256-1, R-3258-1): labelled, never excludes.

Not used: estimate history, IBD ratings (R-2781-1, R-2782-1; no data).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any, cast

import pandas as pd

from stonks.features.library import ttm_from_quarters
from stonks.strategies._common import LakeBarCaches, as_datetime
from stonks.strategies._fundamentals import DEFAULT_MAX_AGE_DAYS, FundamentalsReader
from stonks.strategies.examples._swing_data import (
    Spec,
    decision_day,
    warn_once,
)
from stonks.strategies.examples._swing_events import _known_reports, reaction_days
from stonks.strategies.examples._swing_types import GateResult

__all__ = [
    "SMALL_CAP",
    "fundamentals",
    "fundamentals_classic_values",
    "fundamentals_of",
    "fundamentals_params",
]

SMALL_CAP = 2e9
CATALYST_WINDOW_DAYS = 90
MAX_DILUTION = 0.05

SPEC = Spec(
    (
        "fundamentals_mode",
        "categorical",
        "rank",
        "off",
        ["rank", "off"],
        "rank: business evidence ranks candidates; off: not read.",
    ),
    (
        "runway_gate",
        "bool",
        True,
        False,
        None,
        "A small cap whose cash runs out before its next catalyst is watch-only.",
    ),
)


def fundamentals_params() -> list[Any]:
    return SPEC.list()


def fundamentals_classic_values() -> dict[str, Any]:
    return SPEC.classic_values()


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _rows(lake: Any, statement: str, ticker: str, as_of: Any) -> pd.DataFrame:
    """The statement rows known at the decision, oldest period first."""
    day = decision_day(as_of)
    try:
        if getattr(lake, "pit_session", None) is not None:
            frame = lake.get_statement_history(statement, ticker)  # cached per run, PIT
        else:
            frame = lake.get_statements_as_of(statement, ticker, day)
    except Exception as exc:
        warn_once("statements_failed", statement=statement, error=str(exc))
        return pd.DataFrame()
    if frame is None or frame.empty:
        return pd.DataFrame()
    if "available_date" in frame:
        avail = pd.to_datetime(frame["available_date"])
        frame = frame.loc[(avail <= pd.Timestamp(day)).to_numpy()]
    frame = frame.sort_values("period_end", kind="stable").reset_index(drop=True)
    ends = pd.to_datetime(frame["period_end"])
    if "frequency" in frame:  # old quarters do not count because a year is new
        ends = ends.groupby(frame["frequency"], dropna=False).transform("max")
    return frame.loc[(ends >= _oldest(day)).to_numpy()].reset_index(drop=True)


def _oldest(day: date) -> datetime:
    """A company whose newest report is of an earlier period stopped
    reporting: it has no figures on ``day``."""
    return as_datetime(day - timedelta(days=DEFAULT_MAX_AGE_DAYS))


def _q(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty or "frequency" not in frame:
        return frame
    return cast(pd.DataFrame, frame.loc[(frame["frequency"] == "Q").to_numpy()]).reset_index(
        drop=True
    )


def _a(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty or "frequency" not in frame:
        return frame
    return cast(pd.DataFrame, frame.loc[(frame["frequency"] == "A").to_numpy()]).reset_index(
        drop=True
    )


def _ttm(q: pd.DataFrame, col: str, back: int = 0) -> float | None:
    """Sum of four consecutive quarters ending ``back`` quarters before the
    latest."""
    if col not in q:
        return None
    end = len(q) - back
    return ttm_from_quarters(list(q["period_end"].iloc[:end]), [_num(v) for v in q[col].iloc[:end]])


def _last(frame: pd.DataFrame, *cols: str) -> float | None:
    if frame.empty:
        return None
    row = frame.iloc[-1]
    for col in cols:
        if col in frame:
            v = _num(row[col])
            if v is not None:
                return v
    return None


def _cmp(now: float | None, before: float | None, *, up: bool = True) -> GateResult:
    if now is None or before is None:
        return GateResult("unavailable")
    ok = now > before if up else now < before
    return GateResult("pass" if ok else "fail", {"now": now, "before": before})


def _growth(now: float | None, before: float | None) -> float | None:
    if now is None or before is None or before <= 0:
        return None
    return now / before - 1.0


def fundamentals_of(
    income: pd.DataFrame,
    balance: pd.DataFrame,
    cash: pd.DataFrame,
    eps: pd.DataFrame,
    shares: pd.DataFrame,
    figures: Mapping[str, float | None],
    days_to_report: float | None,
) -> dict[str, Any]:
    """The evidence of one ticker from rows already known at the decision
    (module doc). ``eps`` has ``period_end`` and ``eps_actual``; ``shares``
    has ``date`` and ``shares``, and ``figures`` holds the shared reader's
    ``market_cap``, ``roe``, ``free_cash_flow`` and ``fcf_yield``."""
    iq, cq = _q(income), _q(cash)
    out: dict[str, Any] = {}
    checks: dict[str, GateResult] = {}

    checks["revenue"] = _cmp(_ttm(iq, "revenue"), _ttm(iq, "revenue", 4))
    rev, rev_b = _ttm(iq, "revenue"), _ttm(iq, "revenue", 4)
    op, op_b = _ttm(iq, "operating_income"), _ttm(iq, "operating_income", 4)
    if rev and rev_b and op is not None and op_b is not None and rev > 0 and rev_b > 0:
        checks["margins"] = _cmp(op / rev, op_b / rev_b)
    else:
        checks["margins"] = GateResult("unavailable")
    cfo, cfo_b = _ttm(cq, "operating_cash_flow"), _ttm(cq, "operating_cash_flow", 4)
    if cfo is None or cfo_b is None:
        checks["cash_flow"] = GateResult("unavailable")
    else:
        checks["cash_flow"] = GateResult(
            "pass" if cfo > 0 and cfo >= cfo_b else "fail", {"now": cfo, "before": cfo_b}
        )
    cash_now = _last(balance, "cash_and_short_term_investments", "cash_and_equivalents", "cash")
    debt = _last(balance, "short_long_term_debt_total", "long_term_debt_total", "long_term_debt")
    if cash_now is None or debt is None:
        checks["cash_vs_debt"] = GateResult("unavailable")
    else:
        checks["cash_vs_debt"] = GateResult(
            "pass" if cash_now >= debt else "fail", {"cash": cash_now, "debt": debt}
        )
    sh_now = sh_before = None
    if not shares.empty:
        s = shares.sort_values("date")
        sh_now = _num(s["shares"].iloc[-1])
        last_day = pd.Timestamp(s["date"].iloc[-1])
        older = cast(
            pd.DataFrame,
            s.loc[(pd.to_datetime(s["date"]) <= last_day - pd.Timedelta(days=330)).to_numpy()],
        )
        if not older.empty:
            sh_before = _num(older["shares"].iloc[-1])
    dil = _growth(sh_now, sh_before)
    checks["dilution"] = (
        GateResult("unavailable")
        if dil is None
        else GateResult("pass" if dil <= MAX_DILUTION else "fail", dil)
    )
    out["checks"] = checks
    passed = sum(c.state == "pass" for c in checks.values())
    failed = sum(c.state == "fail" for c in checks.values())
    if passed + failed < 3:
        out["verdict"] = "unavailable"
    elif passed >= 3:
        out["verdict"] = "stronger"
    elif failed >= 3:
        out["verdict"] = "weaker"
    else:
        out["verdict"] = "mixed"

    # CAN SLIM C: EPS and sales year over year on the latest quarter
    out["canslim_c"] = GateResult("unavailable")
    if not eps.empty and "eps_actual" in eps:
        e = eps.dropna(subset=["eps_actual"]).sort_values("period_end")
        vals = [float(v) for v in e["eps_actual"]]
        if len(vals) >= 5:
            now, before = vals[-1], vals[-5]
            if before <= 0:
                out["canslim_c"] = GateResult("unavailable", note="tiny or negative EPS base")
            else:
                g = now / before - 1.0
                sales_q = _growth(
                    _num(iq["revenue"].iloc[-1]) if len(iq) >= 5 else None,
                    _num(iq["revenue"].iloc[-5]) if len(iq) >= 5 else None,
                )
                ok = g >= 0.25 and (sales_q is None or sales_q >= 0.25)
                out["canslim_c"] = GateResult(
                    "pass" if ok else "fail", {"eps_growth": g, "sales_growth": sales_q}
                )
                if len(vals) >= 6 and vals[-6] > 0:
                    out["eps_accelerating"] = bool(g > vals[-2] / vals[-6] - 1.0)
    ia = _a(income)
    out["canslim_a"] = GateResult("unavailable")
    if len(ia) >= 4 and "net_income" in ia:
        ni = [_num(v) for v in ia["net_income"].iloc[-4:]]
        if all(v is not None for v in ni):
            gs = [_growth(ni[i + 1], ni[i]) for i in range(3)]
            if all(g is not None for g in gs):
                ok = all(g is not None and g >= 0.25 for g in gs)
                out["canslim_a"] = GateResult(
                    "pass" if ok else "fail", gs, "net income stands in for EPS"
                )

    ni_ttm = _ttm(iq, "net_income")
    if cfo is not None and ni_ttm is not None and ni_ttm > 0 and rev and abs(ni_ttm) > 0.01 * rev:
        out["earnings_quality"] = GateResult(
            "pass" if cfo / ni_ttm >= 1.0 else "fail", cfo / ni_ttm
        )
    else:
        out["earnings_quality"] = GateResult("unavailable")

    mcap = figures.get("market_cap")
    out["market_cap"] = mcap
    out["runway"] = _runway(cq, cash_now, mcap, days_to_report)
    out["ratios"] = _ratios(iq, balance, cq, figures)
    fcf_yield = out["ratios"].get("fcf_yield")
    out["value_screen"] = (
        "unavailable" if fcf_yield is None else ("value" if fcf_yield >= 0.04 else "not value")
    )
    return out


def _runway(
    cq: pd.DataFrame, cash_now: float | None, mcap: float | None, days_to_report: float | None
) -> GateResult:
    if mcap is None or cash_now is None or cq.empty or "operating_cash_flow" not in cq:
        return GateResult("unavailable")
    if mcap >= SMALL_CAP:
        return GateResult("n/a", mcap, "not a small cap")
    last = _num(cq["operating_cash_flow"].iloc[-1])
    capex = _num(cq["capital_expenditures"].iloc[-1]) if "capital_expenditures" in cq else 0.0
    if last is None:
        return GateResult("unavailable")
    burn = -(last - abs(capex or 0.0))  # quarterly free cash burn
    if burn <= 0:
        return GateResult("pass", None, "no cash burn")
    months = cash_now / (burn / 3.0)
    need_days = (days_to_report or 0.0) + CATALYST_WINDOW_DAYS
    ok = months * 30.4 >= need_days
    return GateResult(
        "pass" if ok else "fail",
        {"months": months, "need_days": need_days},
        "" if ok else "cash may run out before the next catalyst: watch-only",
    )


def _ratios(
    iq: pd.DataFrame, balance: pd.DataFrame, cq: pd.DataFrame, figures: Mapping[str, float | None]
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    ebit = _ttm(iq, "ebit") if "ebit" in iq else None
    assets = _last(balance, "total_assets")
    cur_liab = _last(balance, "current_liabilities")
    if ebit is not None and assets is not None and cur_liab is not None and assets > cur_liab:
        out["roce"] = ebit / (assets - cur_liab)
    roe = figures.get("roe")
    if roe is not None:
        out["roe"] = roe
        out["roe_band"] = "high" if roe >= 0.2 else ("ok" if roe >= 0.15 else "low")
    fcf, fcf_yield = figures.get("free_cash_flow"), figures.get("fcf_yield")
    if fcf is not None:
        out["fcf"] = fcf
        sbc = _ttm(cq, "stock_based_compensation")
        if sbc is not None:
            out["fcf_minus_sbc"] = fcf - sbc
        if fcf_yield is not None:
            out["fcf_yield"] = fcf_yield
    return out


def _figures(
    reader: FundamentalsReader, lake: Any, ticker: str, as_of: Any
) -> dict[str, float | None]:
    """The shared reader's figures, empty without a recent statement."""
    facts = reader.facts(ticker, as_of, lake)
    if facts is None:
        return {}
    price = reader.last_price(lake, ticker, as_of, decision_day(as_of))
    return {**facts.at_price(price), "free_cash_flow": facts.free_cash_flow}


def _shares(lake: Any, ticker: str, as_of: Any, figures: FundamentalsReader) -> pd.DataFrame:
    """The share counts known at the decision, each in today's shares."""
    reader = getattr(lake, "get_shares_outstanding", None)
    if not callable(reader):
        return pd.DataFrame()
    try:
        frame = reader(ticker)
    except Exception as exc:
        warn_once("shares_failed", error=str(exc))
        return pd.DataFrame()
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return pd.DataFrame()
    day = decision_day(as_of)
    if getattr(lake, "pit_session", None) is None:  # the view applies the lag itself
        cutoff = pd.Timestamp(day - timedelta(days=45))
        frame = cast(pd.DataFrame, frame.loc[(pd.to_datetime(frame["date"]) <= cutoff).to_numpy()])
    if frame.empty or pd.to_datetime(frame["date"]).max() < _oldest(day):
        return pd.DataFrame()
    counts = [
        None if (n := _num(shares)) is None else n * figures.split_factor(lake, ticker, d, day)
        for d, shares in zip(frame["date"], frame["shares"], strict=True)
    ]
    return frame.assign(shares=counts)


def fundamentals(
    lake: Any,
    tickers: Sequence[str],
    as_of: Any,
    params: Mapping[str, Any],
    bar_caches: LakeBarCaches | None = None,
) -> dict[str, Mapping[str, Any]]:
    """``{ticker: evidence}`` (module doc); ``{"verdict": "unavailable"}``
    for every ticker with ``fundamentals_mode=off``. Never raises."""
    names = list(dict.fromkeys(tickers))
    if str(SPEC.get(params, "fundamentals_mode")) == "off":
        return {t: {"verdict": "unavailable"} for t in names}
    out: dict[str, Mapping[str, Any]] = {}
    try:
        reader = FundamentalsReader(bar_caches=bar_caches)
        reports = _known_reports(lake, names, as_of)
        day = decision_day(as_of)
        for t in names:
            eps = pd.DataFrame()
            if reports is not None and not reports.empty:
                eps = cast(
                    pd.DataFrame, reports.loc[(reports["ticker"].astype(str) == t).to_numpy()]
                )
            out[t] = fundamentals_of(
                _rows(lake, "income_statement", t, as_of),
                _rows(lake, "balance_sheet", t, as_of),
                _rows(lake, "cash_flow_statement", t, as_of),
                eps,
                _shares(lake, t, as_of, reader),
                _figures(reader, lake, t, as_of),
                _days_to_report(lake, t, day),
            )
    except Exception as exc:
        warn_once("fundamentals_failed", error=str(exc))
        for t in names:
            out.setdefault(t, {"verdict": "unavailable"})
    return out


def _days_to_report(lake: Any, ticker: str, day: Any) -> float | None:
    """Calendar days to the next scheduled report (the announced schedule,
    as the blackout reads it, within ``SCHEDULE_DAYS``), ``None`` when
    none is known."""
    from stonks.strategies.examples._swing_events import SCHEDULE_DAYS, _calendar

    frame = _calendar(lake, [ticker])
    if frame is None or frame.empty:
        return None
    react = reaction_days(frame).dropna()
    horizon = pd.Timestamp(day) + pd.Timedelta(days=SCHEDULE_DAYS)
    ahead = cast(
        pd.Series, react.loc[((react > pd.Timestamp(day)) & (react <= horizon)).to_numpy()]
    )
    if ahead.empty:
        return None
    return float((ahead.min() - pd.Timestamp(day)).days)
