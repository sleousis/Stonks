"""Lab preflight (BL-37): check the data before a lab run spends compute.

:func:`run_preflight` looks at a :class:`~stonks.lab.dataset.LabDataset`
(and optionally the strategy) and returns a :class:`PreflightReport`.
Two issues are always errors because no run can succeed:

* ``empty_universe``: the dataset names no tickers;
* ``no_data``: no universe ticker has a bar of the dataset interval in
  the window.

Everything else is a warning, and an error with ``strict=True``:

* ``missing_data``: some tickers have no bars in the window;
* ``late_start``: a ticker's first bar is well after the window start
  (the EODHD free tier keeps one year);
* ``insufficient_history``: fewer bars up to the window end than the
  strategy's ``required_history_bars``, so it cannot act, or acts without its filter;
* ``short_warmup``: fewer bars before the window start than
  ``required_history_bars``, so the start of the window is spent warming up;
* ``ensure_incomplete``: the data fetch before the run failed, or missed
  some tickers (REQ-DATA-ENS-10). It names them;
* ``quarantined_bars``: ingest rejected bars inside the window;
* ``statement_flags``: the statement audit (BL-36) flagged error rows;
* ``static_universe``: a plain ticker list, which carries survivorship
  bias (P14);
* ``membership_gap``: members of the named universe during the window
  are missing from the dataset (often the delisted ones);
* ``reused_ticker``: a member's key holds a later company's bars (the
  symbol was reused), so the backtest drops that member for its span;
* ``unknown_universe`` (always an error): the named universe has no rows;
* ``no_delisted``: a window of five years or more with no delisted name;
* ``zero_costs``: the dataset charges no costs (BL-13);
* ``short_side_dropped``: the strategy also sells short, and the run's book
  does not (``LabDataset.shorting``), so only its long side is tested;
* ``missing_benchmark``: the benchmark ticker has no bars in the window;
* ``benchmark_no_fx_rates``: the benchmark trades in another currency than the
  book and no rate turns it into the book's;
* ``not_point_in_time``: a strategy that reads statements or estimates
  would read, in some years, values loaded later or with an assumed date
  (REQ-LEAD-HIST-2, :mod:`stonks.lab.evidence`). The details give each
  year's share per evidence grade;
* ``delisted_coverage``: in some years the since-delisted members with a
  statement value trail the active ones by more than 10 points
  (REQ-LEAD-HIST-3, P14);
* ``non_us_not_point_in_time``: it ranks non-US names on statements, which
  are point in time only from the day Stonks began storing them live, so a
  pass is not clean on earlier years (REQ-LEAD-HIST-4).

Three checks on what the basket trades are always errors (REQ-LAB-DATA-15
and REQ-LAB-DATA-16). They read the instrument profiles, and a ticker with
no stored currency or asset class is left out of them:

* ``missing_fx_rates``: part of the basket trades in another currency than
  the book's (``LabDataset.account_currency``), and the stored rates do not
  cover the window. The message names the pair and the command that loads
  it. Pence and pounds are one currency.
* ``asset_class_not_applicable``: the strategy does not declare the
  basket's asset class (``applicable_asset_classes``). It names the class.
* ``mixed_asset_classes``: the basket mixes asset classes and the strategy
  does not declare every one of them. A mix it declares (equity and bond
  for dual momentum) runs.

Two more checks are always errors and run even with no lake:

* ``forecast_unavailable``: the strategy runs a forecaster that is not
  installed on this machine. The message carries the install hint.

* ``forecast_cutoff``: the strategy runs a pretrained forecaster whose
  pretraining cutoff (roadmap 23.11) is on or after the first day of the
  validation window, so the model may have seen the prices it is judged
  on. The strategy names its models with ``forecast_models(params)``.

With no lake the data checks are skipped. The checks only read.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

import pandas as pd

from stonks.backtest.benchmark import normalize_spec
from stonks.features.forecasters.cutoff import cutoff_violations, strategy_forecast_models
from stonks.features.forecasters.registry import forecaster_classes
from stonks.fx.account import gaps_message, load_account_money, rate_gaps
from stonks.lab.ensure_shortfall import EnsureShortfall
from stonks.logging import get_logger
from stonks.strategies.base import SHORT_MODE_PARAM, strategy_data_tickers

Severity = Literal["error", "warning"]

_log = get_logger("stonks.lab.preflight")

#: A first bar more than this many days after the window start is late.
LATE_START_DAYS = 14
#: Windows at least this long should hold a delisted name.
LONG_WINDOW_YEARS = 5
#: Tickers listed in an issue message before it says "and N more".
_SHOWN = 5
#: Tickers the data fetch missed, named in full up to this many.
_FETCH_SHOWN = 50


@dataclass(frozen=True)
class PreflightIssue:
    code: str
    severity: Severity
    message: str
    details: dict[str, Any] = field(default_factory=dict)


class PreflightError(RuntimeError):
    """A preflight with errors. ``report`` holds every issue."""

    def __init__(self, report: PreflightReport) -> None:
        self.report = report
        lines = "\n".join(f"- [{i.code}] {i.message}" for i in report.errors)
        super().__init__(f"lab preflight failed:\n{lines}")


@dataclass
class PreflightReport:
    issues: list[PreflightIssue] = field(default_factory=list)
    #: True when the preflight could not look at data (no lake).
    skipped: bool = False
    #: How point in time the statements and estimates the strategy reads
    #: are, per year (:meth:`stonks.lab.evidence.EvidenceReport.to_dict`),
    #: shown with every result even when each year is clean
    #: (REQ-LEAD-HIST-2). ``None`` when it reads neither.
    evidence: dict[str, Any] | None = None

    @property
    def errors(self) -> list[PreflightIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[PreflightIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def raise_for_errors(self) -> None:
        if self.errors:
            raise PreflightError(self)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "skipped": self.skipped,
            "issues": [asdict(i) for i in self.issues],
            "evidence": self.evidence,
        }


def _names(tickers: list[str], limit: int = _SHOWN) -> str:
    shown = ", ".join(tickers[:limit])
    extra = len(tickers) - limit
    return f"{shown} and {extra} more" if extra > 0 else shown


def _required_history(strategy: Any) -> int:
    if strategy is None:
        return 0
    value = getattr(strategy, "required_history_bars", 0) or 0
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else 0


def run_preflight(
    dataset: Any,
    strategy: Any = None,
    *,
    strict: bool = False,
    universe_id: str | None = None,
    params: Mapping[str, Any] | None = None,
    shortfall: EnsureShortfall | None = None,
) -> PreflightReport:
    """Check ``dataset`` (and ``strategy``'s history needs) before a run.
    ``universe_id`` (default: the dataset's ``universe_id`` attribute, if
    any) names the point-in-time universe the dataset was built from.
    ``params`` are the pinned params, which may pick the forecaster.
    ``shortfall`` is what the data fetch before the run could not get."""
    cutoff_issues = forecast_issues(dataset, strategy, params)
    lake = getattr(dataset, "lake", None)
    if lake is None:
        return PreflightReport(cutoff_issues, skipped=True)
    if universe_id is None:
        universe_id = getattr(dataset, "universe_id", None)
    issues: list[PreflightIssue] = list(cutoff_issues)

    def add(code: str, message: str, *, fatal: bool = False, **details: Any) -> None:
        severity: Severity = "error" if fatal or strict else "warning"
        issues.append(PreflightIssue(code, severity, message, details))

    universe = list(dict.fromkeys(dataset.universe))
    start, end = dataset.start, dataset.end
    interval = dataset.interval
    if not universe:
        add("empty_universe", "the dataset universe is empty: name at least one ticker", fatal=True)
        return PreflightReport(issues)

    if shortfall is not None:
        issues.append(ensure_issue(dataset, universe, shortfall, strict=strict))
    _currency_rates(lake, dataset, universe, add)
    _basket_mix(lake, universe, strategy, params, add)
    _coverage(lake, universe, start, end, interval, _required_history(strategy), add)
    _quality(lake, universe, start, end, interval, add)
    _membership(lake, universe, start, end, universe_id, add)
    if universe_id is not None and universe_id in lake.universe_ids():
        _reused(dataset, lake, universe, start, end, universe_id, add)
    _costs_and_benchmark(lake, dataset, universe, add)
    _short_side(dataset, strategy, params, add)
    _references(lake, dataset, strategy, universe, add)
    evidence = _evidence(lake, strategy, params, universe, start, end, add)

    report = PreflightReport(issues, evidence=evidence)
    for issue in report.issues:
        _log.info("lab.preflight.issue", code=issue.code, severity=issue.severity)
    return report


def _currency_rates(lake: Any, dataset: Any, universe: list[str], add: Any) -> None:
    """Refuse a basket whose shares cannot be turned into the book's one
    currency over the window (module doc)."""
    try:
        money = load_account_money(
            lake,
            universe,
            currency=getattr(dataset, "account_currency", None),
            end=dataset.end,
            interval=dataset.interval,
        )
    except Exception as exc:  # a lake with no profiles: nothing to check
        _log.info("lab.preflight.currencies_skipped", error=str(exc))
        return
    gaps = rate_gaps(money, dataset.start, dataset.end)
    if gaps:
        add(
            "missing_fx_rates",
            gaps_message(money, gaps, dataset.start),
            fatal=True,
            currency=money.currency,
            currencies=_grouped({t: c for t, c in money.foreign.items() if c in gaps}),
        )


def _basket_mix(
    lake: Any,
    universe: list[str],
    strategy: Any,
    params: Mapping[str, Any] | None,
    add: Any,
) -> None:
    """Refuse a basket of an asset class the strategy does not declare
    (module doc). Never blocks a run when the
    profiles cannot be read."""
    try:
        classes = _grouped(_asset_classes(lake, universe))
    except Exception as exc:  # a lake with no profiles: nothing to check
        _log.info("lab.preflight.mix_skipped", error=str(exc))
        return
    if strategy is None or not classes:
        return
    declared = declared_asset_classes(strategy, params)
    foreign = {c: t for c, t in classes.items() if c not in declared}
    if not foreign:
        return
    trades = " and ".join(declared) or "no asset class"
    if len(classes) > 1:
        add(
            "mixed_asset_classes",
            f"the basket mixes asset classes ({_groups(classes)}) but the strategy trades "
            f"{trades} only: drop {_groups(foreign)} or pick a strategy built for the mix",
            fatal=True,
            asset_classes=classes,
            declared=list(declared),
        )
        return
    add(
        "asset_class_not_applicable",
        f"the strategy trades {trades} only, but the basket is {_groups(foreign)}: "
        "pick tickers of a class it trades, or a strategy that trades "
        f"{' and '.join(foreign)}",
        fatal=True,
        asset_classes=classes,
        declared=list(declared),
    )


def declared_asset_classes(strategy: Any, params: Mapping[str, Any] | None = None) -> list[str]:
    """The asset classes ``strategy`` (a class or an instance) declares. A
    class is built with ``params`` first, since a param can change them
    (``asset_classes``, a factor's classes), and the class attribute is
    read when that fails. Strategies that declare nothing trade equities,
    as in production."""
    target = strategy
    if isinstance(strategy, type):
        try:
            target = strategy(dict(params or {}))
        except Exception:  # tuning builds it again and reports the error
            target = strategy
    return [str(c) for c in getattr(target, "applicable_asset_classes", ("equity",))]


def _asset_classes(lake: Any, tickers: list[str]) -> dict[str, str]:
    """``{ticker: asset class}`` for the tickers whose profile has one."""
    df = lake.sql(
        "SELECT id, asset_class FROM instruments WHERE id = ANY(?) AND asset_class IS NOT NULL",
        [sorted(set(tickers))],
    )
    return {str(r["id"]): str(r["asset_class"]) for r in df.to_dict("records")}


def _grouped(by_ticker: Mapping[str, str]) -> dict[str, list[str]]:
    """``{value: [tickers]}``, both sorted."""
    out: dict[str, list[str]] = {}
    for ticker, value in sorted(by_ticker.items()):
        out.setdefault(value, []).append(ticker)
    return dict(sorted(out.items()))


def _groups(groups: Mapping[str, list[str]]) -> str:
    """``"USD for A.US, B.US and GBX for C.LSE"``."""
    parts = [f"{key} for {_names(tickers)}" for key, tickers in groups.items()]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def ensure_issue(
    dataset: Any, universe: list[str], shortfall: EnsureShortfall, *, strict: bool = False
) -> PreflightIssue:
    """``ensure_incomplete``: the fetch before the run failed or missed
    tickers, so the run reads only the prices already stored. The message
    names the tickers with no bars in the window. An error when ``strict``,
    or when nothing is stored at all (the run cannot start, and the reason
    must not get lost)."""
    start, end, interval = dataset.start, dataset.end, dataset.interval
    failed = list(shortfall.failed)
    asked = list(dict.fromkeys([*universe, *failed]))
    cov = dataset.lake.bar_coverage(asked, interval, start, end)
    covered = set(cov[cov["n_window"] > 0]["ticker"]) if not cov.empty else set()
    missing = [t for t in (failed or universe) if t not in covered]
    if shortfall.error is not None:
        lead = f"the data fetch before this run failed: {shortfall.error.rstrip('.')}"
    else:
        lead = (
            f"the data fetch before this run could not get {len(failed)} "
            f"{'ticker' if len(failed) == 1 else 'tickers'}: {_names(failed, _FETCH_SHOWN)}"
        )
    if missing:
        rest = f"No {interval} bars between {start} and {end} for {_names(missing, _FETCH_SHOWN)}"
    else:
        rest = "The run uses the prices already stored, which may be out of date"
    return PreflightIssue(
        "ensure_incomplete",
        "error" if strict or not covered & set(universe) else "warning",
        f"{lead}. {rest}",
        {"failed": failed, "without_data": missing, "error": shortfall.error},
    )


def forecast_issues(
    dataset: Any, strategy: Any, params: Mapping[str, Any] | None = None
) -> list[PreflightIssue]:
    """What stops ``strategy``'s forecasters from running at all: the
    pretraining cutoff, then a model that is not installed here. Both hold
    even with the preflight off."""
    return [
        *forecast_cutoff_issues(dataset, strategy, params),
        *forecast_unavailable_issues(strategy, params),
    ]


def forecast_unavailable_issues(
    strategy: Any, params: Mapping[str, Any] | None = None
) -> list[PreflightIssue]:
    """``forecast_unavailable`` errors for each model ``strategy`` may run
    that is not installed on this machine (REQ-ADV-FCAST-8), or whose
    weights are not in the local cache while downloads are off
    (REQ-ADV-FCAST-9). Without this the run would go on and score a
    strategy that never gets a forecast. An unknown name is the cutoff
    check's to report."""
    if strategy is None:
        return []
    classes = forecaster_classes()
    issues = []
    for model in strategy_forecast_models(strategy, params):
        cls = classes.get(model)
        reason = cls.unavailable_reason() if cls is not None else None
        if reason is None and cls is not None:
            reason = _weights_reason(cls)
        if reason is not None:
            issues.append(
                PreflightIssue(
                    "forecast_unavailable",
                    "error",
                    f"{reason}. Or pick a model that is installed",
                    {"model": model},
                )
            )
    return issues


def _weights_reason(cls: Any) -> str | None:
    """Why a pretrained model's weights cannot load here with downloads
    off; ``None`` for baselines, with downloads on, or when they are here."""
    from stonks.features.forecasters._pretrained import PretrainedForecaster
    from stonks.features.forecasters.runtime import runtime_settings

    if not (isinstance(cls, type) and issubclass(cls, PretrainedForecaster)):
        return None
    if runtime_settings().download_weights:
        return None
    try:
        return cls(local_files_only=True).weights_reason()
    except Exception as exc:  # a model that cannot be described: let the run say
        _log.warning("lab.preflight.weights_check_failed", model=cls.name, error=str(exc))
        return None


def forecast_cutoff_issues(
    dataset: Any, strategy: Any, params: Mapping[str, Any] | None = None
) -> list[PreflightIssue]:
    """``forecast_cutoff`` errors for each model ``strategy`` may run whose
    pretraining cutoff is on or after the validation window's first day.
    The window is taken with no embargo: an embargo only moves it later."""
    if strategy is None:
        return []
    models = strategy_forecast_models(strategy, params)
    if not models:
        return []
    start = dataset.val_window[0]
    issues = []
    for v in cutoff_violations(models, start):
        if v.cutoff is None:
            message = (
                f"unknown forecaster {v.model!r}: its pretraining cutoff is unknown, so no "
                "window can be shown to be out of sample"
            )
        else:
            message = (
                f"the validation window starts {start}, on or before {v.model}'s pretraining "
                f"cutoff {v.cutoff}: the model may have seen those prices. Move the run so "
                f"the validation window starts after {v.cutoff}"
            )
        issues.append(
            PreflightIssue(
                "forecast_cutoff",
                "error",
                message,
                {
                    "model": v.model,
                    "cutoff": v.cutoff.isoformat() if v.cutoff else None,
                    "validation_start": start.isoformat(),
                },
            )
        )
    return issues


def _references(lake: Any, dataset: Any, strategy: Any, universe: list[str], add: Any) -> None:
    """Warn when a ticker the strategy reads but does not trade (RS-01) has
    no bars in the window: the strategy then runs blind or never acts."""
    refs = [
        t
        for t in dict.fromkeys(
            [*getattr(dataset, "reference_tickers", ()), *strategy_data_tickers(strategy)]
        )
        if t not in universe
    ]
    if not refs:
        return
    start, end, interval = dataset.start, dataset.end, dataset.interval
    cov = lake.bar_coverage(refs, interval, start, end)
    covered = set(cov[cov["n_window"] > 0]["ticker"]) if not cov.empty else set()
    missing = [t for t in refs if t not in covered]
    if missing:
        add(
            "missing_reference_data",
            f"the strategy reads {_names(missing)} but they have no {interval} bars between "
            f"{start} and {end}: ingest them, or the strategy runs without its reference",
            tickers=missing,
        )


def _coverage(
    lake: Any,
    universe: list[str],
    start: date,
    end: date,
    interval: Any,
    required: int,
    add: Any,
) -> None:
    cov = lake.bar_coverage(universe, interval, start, end)
    cov = cov[cov["n_window"] > 0] if not cov.empty else cov
    covered = set(cov["ticker"])
    missing = [t for t in universe if t not in covered]
    if not covered:
        add(
            "no_data",
            f"no {interval} bars for any of {_names(universe)} between {start} and {end}: "
            "ingest prices first (stonks ingest prices)",
            fatal=True,
            tickers=missing,
        )
        return
    if missing:
        add(
            "missing_data",
            f"{len(missing)} of {len(universe)} tickers have no {interval} bars between "
            f"{start} and {end}: {_names(missing)}",
            tickers=missing,
        )
    late_cutoff = start + timedelta(days=LATE_START_DAYS)
    late = sorted(
        r.ticker
        for r in cov.itertuples(index=False)
        if pd.Timestamp(r.first_bar).date() > late_cutoff
    )
    if late:
        firsts = {
            r.ticker: str(pd.Timestamp(r.first_bar).date())
            for r in cov.itertuples(index=False)
            if r.ticker in late
        }
        add(
            "late_start",
            f"data for {_names(late)} starts well after the window start {start} "
            "(the EODHD free tier keeps one year of prices)",
            tickers=late,
            first_bars=firsts,
        )
    if required <= 0:
        return
    total = {r.ticker: int(r.n_window) + int(r.n_before) for r in cov.itertuples(index=False)}
    never = sorted(t for t, n in total.items() if n <= required)
    if never:
        add(
            "insufficient_history",
            f"the strategy needs {required} bars of history but {_names(never)} "
            f"have at most {max(total[t] for t in never)} up to {end}, "
            "so it cannot act, or acts without its filter",
            tickers=never,
            required_history_bars=required,
        )
    short = sorted(
        r.ticker
        for r in cov.itertuples(index=False)
        if int(r.n_before) < required and r.ticker not in never
    )
    if short:
        add(
            "short_warmup",
            f"{_names(short)} have fewer than {required} bars before {start}, so the "
            "start of the window is spent warming up: start the lake earlier",
            tickers=short,
            required_history_bars=required,
        )


def _quality(
    lake: Any, universe: list[str], start: date, end: date, interval: Any, add: Any
) -> None:
    quarantined = lake.quarantine_counts(universe, interval, start, end)
    if quarantined:  # REQ-DATA-QUAL-12: say who can release them
        add(
            "quarantined_bars",
            f"{sum(quarantined.values())} bars in the window were quarantined at ingest "
            f"for {_names(sorted(quarantined))}: those days are missing from the data."
            " Ask an admin to check them: only an admin can release a quarantined bar",
            counts=quarantined,
        )
    flags = lake.get_statement_flags(severity="error")
    if not flags.empty:
        flags = flags[
            flags["ticker"].isin(universe)
            & flags["period_end"].map(lambda d: d is not None and d <= end)
        ]
    if not flags.empty:
        counts = {str(k): int(v) for k, v in flags.groupby("ticker").size().items()}
        add(
            "statement_flags",
            f"the statement audit flagged {len(flags)} periods for {_names(sorted(counts))}: "
            "fundamental strategies should skip them (exclude_flagged=True)",
            counts=counts,
        )


def _membership(
    lake: Any,
    universe: list[str],
    start: date,
    end: date,
    universe_id: str | None,
    add: Any,
) -> None:
    if universe_id is None:
        add(
            "static_universe",
            # Survivorship bias (P14), said in words a trader reads.
            "these tickers are a fixed list. Companies that failed, merged or were "
            "delisted since are missing, so a backtest looks better than it should. "
            "Run on a saved universe to include them",
        )
    elif universe_id not in lake.universe_ids():
        add(
            "unknown_universe",
            f"unknown universe {universe_id!r}: it has no universe_membership rows",
            fatal=True,
        )
    else:
        members = lake.members_between(universe_id, start, end)
        never = [t for t in universe if t not in set(members)]
        if never:
            add(
                "not_members",
                f"{len(never)} tickers are never members of {universe_id!r} during the window, "
                f"so the backtest never trades them (point-in-time membership): {_names(never)}",
                tickers=never,
            )
        gap = [t for t in members if t not in set(universe)]
        if gap:
            add(
                "membership_gap",
                f"{len(gap)} members of {universe_id!r} during the window are not in the "
                f"dataset: {_names(gap)}",
                tickers=gap,
            )
    years = (end - start).days / 365.25
    if years >= LONG_WINDOW_YEARS and not lake.delisted_tickers(universe):
        add(
            "no_delisted",
            f"a {years:.1f} year window with no delisted name in the universe is "
            "probably survivors only (P14)",
        )


def _reused(
    dataset: Any,
    lake: Any,
    universe: list[str],
    start: date,
    end: date,
    universe_id: str,
    add: Any,
) -> None:
    reused = getattr(dataset, "reused_members", None)
    if reused is None:
        from stonks.universes.member_series import find_reused

        reused = find_reused(lake, universe_id, universe, end)
    inside = [
        r for r in reused if r.start_date <= end and (r.end_date is None or r.end_date > start)
    ]
    if not inside:
        return
    tickers = sorted({r.ticker for r in inside})
    shown = "; ".join(r.describe() for r in inside[:_SHOWN])
    extra = len(inside) - _SHOWN
    add(
        "reused_ticker",
        f"{len(tickers)} members of {universe_id!r} read a ticker whose stored bars start well "
        "after they joined: the symbol was reused by a later company, so the backtest drops "
        f"them for those spans: {shown}"
        + (f" and {extra} more" if extra > 0 else "")
        + ". Add a symbol change if the member was renamed",
        tickers=tickers,
    )


def _evidence(
    lake: Any,
    strategy: Any,
    params: Mapping[str, Any] | None,
    universe: list[str],
    start: date,
    end: date,
    add: Any,
) -> dict[str, Any] | None:
    """REQ-LEAD-HIST-2 to -4 for a strategy that reads statements or
    estimates (its declared ``data_tables``): the warnings, and the whole
    per-year report for the result."""
    from stonks.lab.evidence import issues_of, strategy_report

    report = strategy_report(lake, strategy, params, universe, start, end)
    if report is None:
        return None
    for code, message, details in issues_of(report):
        add(code, message, **details)
    return report.to_dict()


def _short_side(dataset: Any, strategy: Any, params: Mapping[str, Any] | None, add: Any) -> None:
    from stonks.lab.manifest import strategy_layers

    if getattr(dataset, "shorting", None) is not None:
        return
    for layer, given in strategy_layers(strategy, params):
        if getattr(layer, "supports_short", False) is True or (
            getattr(layer, "short_capable", False) and given.get(SHORT_MODE_PARAM) == "short"
        ):
            add(
                "short_side_dropped",
                "this strategy also sells short, and the test cannot: its short trades are "
                "left out, so the result is about its long side only",
            )
            return


def _costs_and_benchmark(lake: Any, dataset: Any, universe: list[str], add: Any) -> None:
    from stonks.lab.runner import costs_are_zero  # the one cost test (BL-13)

    if costs_are_zero(getattr(dataset, "costs", None)):
        add(
            "zero_costs",
            "every backtest of this run ignores fees, spread and impact: configure "
            "[backtest.costs] or pass a cost model",
        )
    spec = normalize_spec(getattr(dataset, "benchmark", None))
    if spec is None or spec in ("auto", "ew"):
        return
    cov = lake.bar_coverage([spec], dataset.interval, dataset.start, dataset.end)
    if cov.empty or int(cov["n_window"].sum()) == 0:
        add(
            "missing_benchmark",
            f"benchmark {spec!r} has no {dataset.interval} bars in the window: ingest it "
            "or pick another benchmark",
            benchmark=spec,
        )
        return
    try:
        money = load_account_money(
            lake,
            universe,
            currency=getattr(dataset, "account_currency", None),
            also=[spec],
            end=dataset.end,
            interval=dataset.interval,
        )
    except Exception as exc:  # a lake with no profiles: nothing to check
        _log.info("lab.preflight.benchmark_currency_skipped", error=str(exc))
        return
    code = money.foreign.get(spec)
    if code and code in (gaps := rate_gaps(money, dataset.start, dataset.end)):
        add(
            "benchmark_no_fx_rates",
            f"benchmark {spec!r} trades in {code} and the test keeps its money in "
            f"{money.currency}, but there is {gaps[code]}, so the comparison is left out or "
            "starts late",
            benchmark=spec,
        )
