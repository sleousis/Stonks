"""The playbook engine of ``investments_swing`` (design 4.1).

``InvestmentsSwing`` runs this engine whenever a parameter the full
playbook extension added is off its classic value, or a setup beyond the
old three is on. The classic engine (``_scan``, ``_replay``, ``_manage``)
stays untouched for everything else.

One decision, in order:

1. Per ticker, from bars only: the indicator banks of the active setups and
   exits, the plans of every bar (``scan_plans``), the settle point and the
   replay (``replay_plans``). A past bar's plan passes through
   :meth:`_pb_gate`, the context of its own day (RS rank, market state,
   universe eligibility, the reaction-day wait).
2. Today's entries: the earnings blackout, the gate of today, the optional
   sector and catalyst gates, the runway gate, then the evidence that ranks
   them (``score``) and the report (four verdicts, ``decision_context``).
3. ``decide``: exits and partial sales, then entries best score first through
   the monthly risk budget and the loss pause (``portfolio_check``) and risk
   sizing (``size_order``). Buys are limits at the plan's maximum entry when
   ``max_fill_policy`` is ``exit`` (R-553-1, R-1676-1, C7).

Point in time (P12): every lake read takes the decision's ``as_of`` or a
past bar's own day; the bars are those complete at the session cutoff.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.core.types import Order, Portfolio
from stonks.features.swing import ibd_weighted_return
from stonks.logging import get_logger
from stonks.strategies._common import as_datetime, is_fresh, iso
from stonks.strategies.examples._cross_section import session_cutoff
from stonks.strategies.examples._swing_types import (
    Bars,
    Evidence,
    ExitInputs,
    GateDecision,
    GateResult,
    IndicatorBank,
    MarketState,
    Outcome,
    Plan,
    ScanInputs,
    SectorView,
)

_log = get_logger("stonks.strategies.investments_swing")

_COLUMNS = ("open", "high", "low", "close", "volume")
_EPS_SCORE = 1e-6
#: The setup whose Trend Template includes the RS rank (classic ``_gate``).
_RS_GATED = frozenset({"breakout"})
#: Sessions of dollar volume the liquidity cap reads (design 3.5).
_ADV_BARS = 20


@dataclass(frozen=True)
class PlaybookEval:
    """One ticker's replay at a decision, with what ranks and reports it."""

    outcome: Outcome
    rs_return: float | None
    settled: bool
    bars: Bars
    ind: IndicatorBank
    inputs: ScanInputs


@dataclass(frozen=True)
class Admitted:
    """Today's entry that passed every gate."""

    plan: Plan
    multiplier: float
    evidence: Evidence | None = None
    context: Mapping[str, Any] = field(default_factory=dict)
    adv_dollars: float | None = None

    def in_money(self, unit: float) -> Admitted:
        """The plan and the traded value in a book's money."""
        if unit == 1.0:
            return self
        adv = None if self.adv_dollars is None else self.adv_dollars * unit
        return replace(self, plan=self.plan.in_money(unit), adv_dollars=adv)


@dataclass(frozen=True)
class PlaybookEvaluation:
    at: datetime
    states: dict[str, Outcome]
    scores: dict[str, float]
    entries: dict[str, Admitted]
    sectors: SectorView | None = None

    def in_money(self, book: Portfolio) -> PlaybookEvaluation:
        """Every plan and stop in ``book``'s money, the bars' unit undone."""
        if not book.price_units:
            return self
        return replace(
            self,
            states={t: o.in_money(book.unit(t)) for t, o in self.states.items()},
            entries={t: a.in_money(book.unit(t)) for t, a in self.entries.items()},
        )


def _replace_plan(plan: Plan, **changes: Any) -> Plan:
    from dataclasses import replace

    return replace(plan, **changes)


def _adv_dollars(bars: Bars) -> float | None:
    """Mean dollar volume of the last 20 completed sessions."""
    c, v = bars.close[-_ADV_BARS:], bars.volume[-_ADV_BARS:]
    if len(c) < _ADV_BARS:
        return None
    with np.errstate(invalid="ignore"):
        value = float(np.nanmean(c * v))
    return value if math.isfinite(value) else None


def _align(stamps: np.ndarray, other: tuple[np.ndarray, np.ndarray] | None) -> np.ndarray | None:
    """``other``'s closes on ``stamps`` (NaN where it has no bar)."""
    if other is None or len(other[0]) == 0:
        return None
    o_stamps, o_close = other
    o_stamps = o_stamps.astype(stamps.dtype)
    pos = np.searchsorted(o_stamps, stamps)
    at = np.minimum(pos, len(o_stamps) - 1)
    hit = (pos < len(o_stamps)) & (o_stamps[at] == stamps)
    out = np.full(len(stamps), np.nan)
    out[hit] = o_close[at[hit]]
    return out


class _CalendarCache:
    """A stand-in lake for ``event_arrays``: the earnings schedule of the
    whole lake read once, then served per ticker from memory."""

    def __init__(self, lake: Any) -> None:
        self.lake = lake
        self._by_ticker: dict[str, pd.DataFrame] | None = None
        self._empty: pd.DataFrame | None = None

    def get_earnings_calendar(self, tickers: Sequence[str] | None = None) -> pd.DataFrame:
        if self._by_ticker is None:
            reader = getattr(self.lake, "get_earnings_calendar", None)
            frame = reader() if callable(reader) else None
            if not isinstance(frame, pd.DataFrame):
                frame = pd.DataFrame({"ticker": [], "report_date": []})
            self._empty = frame.iloc[0:0]
            self._by_ticker = {str(t): g for t, g in frame.groupby("ticker", sort=False)}
        assert self._empty is not None
        if tickers is None:
            return pd.concat([self._empty, *self._by_ticker.values()])
        parts = [self._by_ticker[t] for t in tickers if t in self._by_ticker]
        return pd.concat(parts) if parts else self._empty

    def _reactions(self, ticker: str) -> np.ndarray:
        """The sorted reaction days of ``ticker`` (``reaction_days``), once."""
        from stonks.strategies.examples._swing_events import reaction_days

        memo = self.__dict__.setdefault("_reaction_memo", {})
        if ticker not in memo:
            frame = self.get_earnings_calendar([ticker])
            days = np.array([], dtype="datetime64[D]")
            if not frame.empty:
                react = reaction_days(frame).dropna()
                days = np.unique(
                    np.array([pd.Timestamp(x).date() for x in react], dtype="datetime64[D]")
                )
            memo[ticker] = days
        return memo[ticker]

    def arrays(self, ticker: str, stamps: np.ndarray, as_of: Any) -> tuple[np.ndarray, np.ndarray]:
        """``event_arrays(self, ticker, stamps, as_of)`` with the reaction
        days read once per run: equal values, checked by a test."""
        from stonks.strategies.examples._swing_data import decision_day
        from stonks.strategies.examples._swing_events import SCHEDULE_DAYS

        n = len(stamps)
        to_reaction = np.full(n, np.inf)
        on = np.zeros(n, dtype=bool)
        if n == 0:
            return to_reaction, on
        react = self._reactions(ticker)
        horizon = np.datetime64(decision_day(as_of) + timedelta(days=SCHEDULE_DAYS), "D")
        react = react[react <= horizon]
        if len(react) == 0:
            return to_reaction, on
        days = np.asarray(stamps).astype("datetime64[D]")
        last = days[-1]
        past = react[react <= last]
        pos_past = np.searchsorted(days, past)
        pos_past = pos_past[pos_past < n]
        on[pos_past] = True
        future = react[react > last]
        ahead = np.busday_count(last, future).astype(float) + (n - 1)
        pos_arr = np.sort(np.concatenate([pos_past.astype(float), ahead]))
        if len(pos_arr) == 0:
            return to_reaction, on
        idx = np.arange(n, dtype=float)
        k = np.searchsorted(pos_arr, idx, side="left")
        has = k < len(pos_arr)
        to_reaction[has] = pos_arr[k[has]] - idx[has]
        return to_reaction, on


class PlaybookEngine:
    """Mixin of :class:`InvestmentsSwing` that holds the playbook engine.
    Relies on the host's ``params``, ``_warm``, ``_bar_caches``,
    ``_memoized``, ``_ranks_at``, ``_universe``, ``_index`` and ``_order``."""

    params: dict[str, Any]
    _warm: int
    _index: str
    id: str

    # ---- set up ---------------------------------------------------------------------

    def _playbook_init(self) -> None:
        from stonks.strategies.examples._swing_portfolio import RiskLedger
        from stonks.strategies.examples._swing_setups import (
            indicator_needs,
            parse_setups,
            setup_classes,
            share_structures,
        )

        ids = parse_setups(str(self.params["setups"]))
        self._pb_active = tuple(cls(self.params) for cls in setup_classes() if cls.id in ids)
        share_structures(self._pb_active)
        self._pb_needs = indicator_needs(ids, self.params)
        self._pb_ledger = RiskLedger()
        #: Buys sent and not yet seen in the portfolio: ticker -> (price, stop, at).
        self._pb_pending: dict[str, tuple[float, float, datetime]] = {}
        self._pb_last: PlaybookEvaluation | None = None
        #: Names whose profiles the next profile read fetches together.
        self._pb_profile_batch: list[str] = []
        #: Rules that read the report days (C17, C18).
        self._pb_events = str(self.params.get("earnings_hold", "hold")) == "exit" or bool(
            self.params.get("earnings_wait", False)
        )

    # ---- day context ----------------------------------------------------------------

    def _market_at(self, lake: Any, universe: Sequence[str], day: Any) -> MarketState:
        from stonks.strategies.examples._swing_market import market_state

        at = as_datetime(day)
        return self._memoized(  # type: ignore[attr-defined]
            lake,
            ("market", at, tuple(universe)),
            lambda: market_state(lake, list(universe), at, self.params, self._bar_caches),  # type: ignore[attr-defined]
        )

    def _sectors_at(self, lake: Any, universe: Sequence[str], day: Any) -> SectorView:
        from stonks.strategies.examples._swing_sectors import sector_view

        at = as_datetime(day)
        return self._memoized(  # type: ignore[attr-defined]
            lake,
            ("sectors", at, tuple(universe)),
            lambda: sector_view(lake, list(universe), at, self.params, self._bar_caches),  # type: ignore[attr-defined]
        )

    def _eligible_at(self, lake: Any, ticker: str, day: Any) -> bool:
        """Universe eligibility of ``ticker`` on ``day`` (R-4128-1, R-1769-1);
        always true with ``universe_gates`` off."""
        if not bool(self.params.get("universe_gates", False)):
            return True
        from stonks.strategies.examples._swing_universe import eligibility

        at = as_datetime(day)

        def compute() -> bool:
            found = eligibility(lake, [ticker], at, self.params, self._bar_caches)  # type: ignore[attr-defined]
            got = found.get(ticker)
            return True if got is None else bool(got.ok)

        return self._memoized(lake, ("eligible", at, ticker), compute)  # type: ignore[attr-defined]

    def _pb_long_trend_ema(
        self, cache: Any, cutoff: datetime, windows: Mapping[str, Bars], banks: Sequence[Any]
    ) -> None:
        """The trend gate's EMA from a history 4 spans longer than the
        window, so a past bar's gate does not depend on how many bars the
        decision read (design C8, R-3233-1)."""
        from stonks.strategies.examples._swing_setups._indicators import long_emas, warm_up_bars

        span = int(self.params.get("trend_gate_ema", 0))
        if span <= 0 or not windows:
            return
        name = f"ema:{span}"
        histories: list[np.ndarray] = []
        lengths: list[int] = []
        for ticker, bars in windows.items():
            n = len(bars) + warm_up_bars(span)
            _, cols = cache.last_n_arrays(ticker, Interval.DAY_1, cutoff, n, ("close",))
            closes = cols["close"]
            if len(closes) < len(bars):  # a shorter read than the window: keep the bank's
                closes = bars.close
            histories.append(closes[-n:])
            lengths.append(len(bars))
        for bank, ema in zip(banks, long_emas(histories, span, lengths), strict=True):
            bank.put(name, ema)

    def _pb_eligible_series(self, lake: Any, ticker: str, bars: Bars) -> np.ndarray | None:
        """The universe gate of every bar of a US window at once, from its
        own bars and the static profile (read once per run); ``None`` for a
        listing that needs the per-day check."""
        from stonks.strategies.examples._swing_data import base_lake
        from stonks.strategies.examples._swing_universe import eligible_series, profiles

        base = base_lake(lake)
        memo = self.__dict__.get("_pb_profiles")
        if memo is None or memo[0] is not base:
            memo = (base, {})
            self.__dict__["_pb_profiles"] = memo
        known: dict[str, dict[str, Any] | None] = memo[1]
        if ticker not in known:
            names = [t for t in self._pb_profile_batch if t not in known] or [ticker]
            found = profiles(lake, names)
            for t in names:
                known[t] = found.get(t)
            known.setdefault(ticker, None)
        return eligible_series(ticker, bars, known[ticker], self.params)

    # ---- per ticker -----------------------------------------------------------------

    def _pb_ticker_states(
        self,
        tickers: Sequence[str],
        as_of: Any,
        lake: Any,
        *,
        first_n: int | None = None,
        universe: Sequence[str] | None = None,
    ) -> dict[str, PlaybookEval]:
        from stonks.strategies.examples._swing_setups._indicators import build_banks

        if lake is None:
            return {}
        _, cutoff = session_cutoff(as_of)
        cache = self._bar_caches.for_lake(lake)  # type: ignore[attr-defined]
        max_hold = int(self.params["max_hold_bars"])
        n = first_n or self._warm + 3 * max_hold
        windows: dict[str, Bars] = {}
        for ticker in tickers:
            if not is_fresh(cache, ticker, cutoff):
                continue
            stamps, cols = cache.last_n_arrays(ticker, Interval.DAY_1, cutoff, n, _COLUMNS)
            if len(stamps) >= self._warm:
                windows[ticker] = Bars(
                    stamps, cols["open"], cols["high"], cols["low"], cols["close"], cols["volume"]
                )
        names = list(universe) if universe is not None else self._universe(lake)  # type: ignore[attr-defined]
        self._pb_profile_batch = list(windows)
        span = int(self.params.get("trend_gate_ema", 0))
        needs = self._pb_needs - {f"ema:{span}"} if span > 0 else self._pb_needs
        banks = build_banks(list(windows.values()), needs, self.params)
        self._pb_long_trend_ema(cache, cutoff, windows, banks)
        out: dict[str, PlaybookEval] = {}
        for (ticker, bars), ind in zip(windows.items(), banks, strict=True):
            ev = self._pb_window(ticker, bars, ind, n, cache, cutoff, as_of, lake, names)
            if ev is None:  # no settle point in n bars: read twice as many
                ev = self._pb_ticker_states(
                    [ticker], as_of, lake, first_n=2 * n, universe=names
                ).get(ticker)
            if ev is not None:
                out[ticker] = ev
        return out

    def _pb_inputs(
        self, ticker: str, bars: Bars, cache: Any, cutoff: datetime, as_of: Any, lake: Any,
        universe: Sequence[str],
    ) -> tuple[ScanInputs, np.ndarray]:  # fmt: skip
        """The scan inputs from outside the ticker's bars, on its stamps, and
        the sessions to its next earnings reaction."""
        from stonks.strategies.examples._swing_events import early_closes

        index_close = None
        if self._index:
            index_close = _align(bars.stamps, self._history(cache, self._index, cutoff))
        sector_close = None
        etf = self._sectors_at(lake, universe, as_of).ticker_etf.get(ticker)
        if etf:
            sector_close = _align(bars.stamps, self._history(cache, etf, cutoff))
        if self._pb_events:
            sessions, reaction = self._pb_calendar(lake).arrays(ticker, bars.stamps, as_of)
        else:  # no rule reads the report days: skip the calendar
            sessions = np.full(len(bars), np.inf)
            reaction = np.zeros(len(bars), dtype=bool)
        inputs = ScanInputs(
            index_close=index_close,
            sector_close=sector_close,
            early_close=early_closes(bars.stamps, None),
            reaction_session=reaction,
            first=self._warm - 1,
        )
        return inputs, sessions

    def _pb_calendar(self, lake: Any) -> _CalendarCache:
        """The run's earnings schedule, read once (``event_arrays`` reads the
        schedule behind the point-in-time view by report date only, so one
        read serves every decision of the run)."""
        from stonks.strategies.examples._swing_data import base_lake

        base = base_lake(lake)
        found = self.__dict__.get("_pb_calendar_cache")
        if found is None or found.lake is not base:
            found = _CalendarCache(base)
            self.__dict__["_pb_calendar_cache"] = found
        return found

    def _history(
        self, cache: Any, ticker: str, cutoff: datetime
    ) -> tuple[np.ndarray, np.ndarray] | None:
        """Every close of ``ticker`` complete at ``cutoff``, read once per
        decision (every name on the day asks for the same series)."""
        memo = self.__dict__.setdefault("_pb_history", {})
        key = (id(cache), ticker, cutoff)
        if key not in memo:
            if len(memo) > 64:
                memo.clear()
            stamps, cols = cache.last_n_arrays(ticker, Interval.DAY_1, cutoff, 1 << 30, ("close",))
            memo[key] = (stamps, cols["close"]) if len(stamps) else None
        return memo[key]

    def _pb_window(
        self,
        ticker: str,
        bars: Bars,
        ind: IndicatorBank,
        n: int,
        cache: Any,
        cutoff: datetime,
        as_of: Any,
        lake: Any,
        universe: Sequence[str],
    ) -> PlaybookEval | None:
        from stonks.strategies.examples._swing_setups import scan_plans
        from stonks.strategies.examples._swing_setups._replay import replay_plans, settle_point

        inputs, sessions = self._pb_inputs(ticker, bars, cache, cutoff, as_of, lake, universe)
        plans = scan_plans(self._pb_active, bars, ind, inputs)
        settle = settle_point(plans, int(self.params["max_hold_bars"]), self._warm)
        if settle is None and len(bars) >= n:
            return None
        start = settle + 1 if settle is not None else self._warm - 1
        weekly = ind.get("weekly_impulse") if "weekly_impulse" in self._pb_needs else None
        xin = ExitInputs(sessions_to_reaction=sessions, weekly_impulse=weekly)
        gate = self._pb_gate_for(ticker, bars, inputs, as_of, lake, universe)
        outcome = replay_plans(bars, ind, plans, gate, xin, start, self.params)
        return PlaybookEval(
            outcome, ibd_weighted_return(bars.close), settle is not None, bars, ind, inputs
        )

    def _pb_gate_for(
        self,
        ticker: str,
        bars: Bars,
        inputs: ScanInputs,
        as_of: Any,
        lake: Any,
        universe: Sequence[str],
    ):
        """The :data:`EntryGate` of one ticker's replay: the context of each
        plan's own day."""
        last = len(bars) - 1
        stamps = bars.stamps
        wait = bool(self.params.get("earnings_wait", False))
        gates_on = bool(self.params.get("universe_gates", False))
        series = self._pb_eligible_series(lake, ticker, bars) if gates_on else None

        def gate(i: int, plan: Plan) -> GateDecision:
            # R-4004-9: no entry on a report's reaction session; the bar is
            # skipped, so a day-2 trigger can still open
            if wait and bool(inputs.reaction_session[i]):
                return GateDecision(0.0, occupy=False, reasons=("earnings_reaction",))
            day = as_of if i == last else stamps[i].astype("datetime64[us]").item()
            if gates_on:
                ok = bool(series[i]) if series is not None else self._eligible_at(lake, ticker, day)
                if not ok:
                    return GateDecision(0.0, occupy=False, reasons=("universe",))
            if not plan.alternates and i != last:
                # a lone past plan occupies the replay whatever its context
                # says (classic ``_resolve``), so its day need not be read;
                # the universe gate above can still skip it
                return GateDecision(1.0)
            return self._pb_context_gate(ticker, plan, lake, universe, day)

        return gate

    def _pb_context_gate(
        self, ticker: str, plan: Plan, lake: Any, universe: Sequence[str], day: Any
    ) -> GateDecision:
        """The RS rank and the market state of ``day`` (classic ``_gate``)."""
        from stonks.strategies.examples._swing_setups.breakout import template_gates

        p = self.params
        if (
            plan.setup in _RS_GATED
            and template_gates(p)
            and self._ranks_at(lake, universe, day).get(ticker, -1.0) < float(p["min_rs_rank"])  # type: ignore[attr-defined]
        ):
            return GateDecision(0.0, reasons=("rs_rank",))
        state = self._market_at(lake, universe, day)
        mult = float(state.family_mult.get(plan.family, 0.0))
        if mult <= 0:
            return GateDecision(0.0, reasons=(f"regime_{state.regime}",))
        return GateDecision(mult)

    # ---- the cross section ----------------------------------------------------------

    def _pb_evaluate(self, tickers: Sequence[str], as_of: Any, lake: Any) -> PlaybookEvaluation:
        from stonks.strategies.examples._swing_events import blackout

        at = as_datetime(as_of)
        universe = list(dict.fromkeys(tickers))
        evals = self._pb_ticker_states(universe, as_of, lake, universe=universe)
        ranks = self._ranks_at(lake, universe, as_of)  # type: ignore[attr-defined]
        states = {t: e.outcome for t, e in evals.items()}
        entering = [t for t, s in states.items() if s.action == "enter"]
        view = self._sectors_at(lake, universe, as_of) if entering else None
        admitted: dict[str, Admitted] = {}
        if entering:
            days = int(self.params["earnings_blackout_days"])
            blocked = blackout(lake, entering, as_of, self.params) if days > 0 else set()
            for t in entering:
                held = states[t].held
                if held is None or t in blocked:
                    continue
                plan = held.plan
                decision = self._pb_gate_for(
                    t, evals[t].bars, evals[t].inputs, as_of, lake, universe
                )(len(evals[t].bars) - 1, plan)
                if decision.multiplier > 0:
                    admitted[t] = Admitted(plan, decision.multiplier)
            if admitted and bool(self.params.get("index_first", False)):
                from stonks.strategies.examples._swing_universe import index_first, index_union

                members = index_union(lake, as_of, self.params)
                kept, dropped = index_first({t: a.plan.setup for t, a in admitted.items()}, members)
                if dropped:
                    _log.info("investments_swing.index_first", waiting=sorted(dropped))
                admitted = {t: a for t, a in admitted.items() if t in kept}
            admitted = self._pb_rank_and_report(admitted, evals, ranks, view, as_of, lake)
        scores: dict[str, float] = {}
        for t, s in states.items():
            if s.action in ("hold", "partial", "add"):
                scores[t] = max(ranks.get(t, 0.0) / 100.0, _EPS_SCORE)
        for t, a in admitted.items():
            scores[t] = max(float(a.context.get("score", ranks.get(t, 0.0) / 100.0)), _EPS_SCORE)
        return PlaybookEvaluation(at, states, scores, admitted, view)

    def _pb_rank_and_report(
        self,
        admitted: dict[str, Admitted],
        evals: Mapping[str, PlaybookEval],
        ranks: Mapping[str, float],
        view: SectorView | None,
        as_of: Any,
        lake: Any,
    ) -> dict[str, Admitted]:
        """The optional gates of today's entries (sector, catalyst, runway,
        Minervini in ``separate`` mode only ranks), their evidence, score and
        report."""
        if not admitted:
            return admitted
        from stonks.features.swing_flow import flow_evidence
        from stonks.strategies.examples._swing_events import catalysts
        from stonks.strategies.examples._swing_evidence import event_evidence
        from stonks.strategies.examples._swing_fundamentals import fundamentals
        from stonks.strategies.examples._swing_minervini import minervini_assess
        from stonks.strategies.examples._swing_ownership import ownership
        from stonks.strategies.examples._swing_rank import score
        from stonks.strategies.examples._swing_report import decision_context, verdicts
        from stonks.strategies.examples._swing_strength import strength

        p = self.params
        names = list(admitted)
        assert view is not None
        strong = strength(lake, names, as_of, view, p, self._bar_caches)  # type: ignore[attr-defined]
        business = fundamentals(lake, names, as_of, p, self._bar_caches)  # type: ignore[attr-defined]
        owners = ownership(lake, names, as_of, p)
        cats = catalysts(lake, names, as_of, p, self._bar_caches)  # type: ignore[attr-defined]
        plans = {t: a.plan for t, a in admitted.items()}
        events = event_evidence(
            lake,
            plans,
            as_of,
            view.ticker_etf,
            p,
            self._bar_caches,  # type: ignore[attr-defined]
        )
        exempt = set(
            filter(None, (s.strip() for s in str(p.get("sector_gate_exempt", "")).split(",")))
        )
        out: dict[str, Admitted] = {}
        for t, a in admitted.items():
            ev = evals[t]
            rs = ranks.get(t)
            evidence = Evidence(
                rs_rank=rs,
                strength=strong.get(t, {}),
                sector=self._sector_evidence(t, view),
                flow=flow_evidence(ev.bars, ev.ind),
                ownership=owners.get(t, {}),
                business=business.get(t, {}),
                catalyst=str(cats.get(t, "unavailable")),
                minervini=minervini_assess(ev.bars, rs, p),
                events=events.get(t, {}),
            )
            gates = self._optional_gates(t, evidence, view, exempt)
            failed = [name for name, g in gates.items() if g.state == "fail"]
            if failed:
                continue
            value = float(score(a.plan, evidence, view, t, p))
            found = verdicts(a.plan, evidence, gates, p)
            context = decision_context(
                ticker=t,
                plan=a.plan,
                multiplier=a.multiplier,
                score=value,
                evidence=evidence,
                verdicts=found,
                gates=gates,
                status=ev.outcome.status,
                params=p,
            )
            out[t] = Admitted(a.plan, a.multiplier, evidence, context, _adv_dollars(ev.bars))
        return out

    @staticmethod
    def _sector_evidence(ticker: str, view: SectorView) -> dict[str, Any]:
        etf = view.ticker_etf.get(ticker)
        return {
            "etf": etf,
            "leader": etf in view.leaders if etf else None,
            "proxy": ticker in view.proxied,
            "label": None
            if etf is None or etf in view.leaders
            else "outside the 3 leading sectors",
            "returns": dict(view.etf_returns.get(etf, {})) if etf else {},
            "stale": view.stale,
        }

    def _optional_gates(
        self, ticker: str, ev: Evidence, view: SectorView, exempt: set[str]
    ) -> dict[str, GateResult]:
        """Gates that are rank-only by default (design 1, C14 and 4.3) and
        the runway gate (R-2061-1). ``unavailable`` never fails (R-1330-1)."""
        p = self.params
        gates: dict[str, GateResult] = {}
        etf = view.ticker_etf.get(ticker)
        if str(p.get("sector_mode", "rank")) == "gate" and ticker not in exempt:
            if etf is None:
                gates["sector"] = GateResult("unavailable", None, "no sector")
            else:
                ok = etf in view.leaders
                gates["sector"] = GateResult("pass" if ok else "fail", etf)
        else:
            gates["sector"] = GateResult("n/a", etf)
        if str(p.get("catalyst_mode", "off")) == "gate":
            status = ev.catalyst
            if status == "unavailable":
                gates["catalyst"] = GateResult("unavailable")
            else:
                ok = status in ("recently_triggered", "upcoming")
                gates["catalyst"] = GateResult("pass" if ok else "fail", status)
        runway = ev.business.get("runway") if isinstance(ev.business, Mapping) else None
        if bool(p.get("runway_gate", False)) and isinstance(runway, GateResult):
            gates["runway"] = runway
        return gates

    # ---- decide ---------------------------------------------------------------------

    def _pb_decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> list[Order]:
        from stonks.strategies.examples._swing_portfolio import portfolio_check
        from stonks.strategies.examples._swing_setups._exits import partial_plan
        from stonks.strategies.examples._swing_sizing import size_order

        p = self.params
        at = as_datetime(as_of)
        last = self._pb_last
        ev = last.in_money(portfolio) if last is not None and last.at == at else None
        picked = {t: r for r, t in my_picks if r > 0}
        held = {t: q for t, q in sorted(portfolio.positions.items()) if q > 0}
        self._pb_settle_pending(held)
        orders: list[Order] = []
        cash = float(portfolio.cash)
        for t, qty in held.items():
            state = ev.states.get(t) if ev is not None else None
            price = prices.get(t)
            if t not in picked:
                orders.append(self._order("sell", t, qty, at))  # type: ignore[attr-defined]
            elif state is not None and state.action == "partial" and state.held is not None:
                part = qty * partial_plan(state.held.plan, p)[0]
                if part <= 0:
                    continue
                orders.append(self._order("sell", t, part, at, token="partial"))  # type: ignore[attr-defined]
            else:
                continue
            if price and price > 0:
                cash += orders[-1].quantity * price
                self._pb_ledger.record_sell(t, orders[-1].quantity, float(price), at)
        if ev is None:
            if any(t not in held for t in picked):
                _log.warning("investments_swing.no_evaluation", as_of=iso(at))
            return orders
        equity = float(portfolio.cash) + sum(
            q * float(prices.get(t) or 0.0) for t, q in held.items()
        )
        memory = str(p.get("risk_memory", "none")) == "run"
        month_start = self._pb_ledger.month_start_equity(at, equity) if memory else equity
        open_count = sum(1 for t in held if t in picked)
        outcomes = {t: ev.states[t] for t in held if t in ev.states}
        # adds to winners (``allow_adds``, R-556-1, R-896-1): the replay
        # raised the stop; the tranche is sized on the risk to that stop
        for t in sorted(held):
            state = outcomes.get(t)
            price = prices.get(t)
            if t not in picked or state is None or state.action != "add" or not price:
                continue
            assert state.held is not None
            plan = _replace_plan(state.held.plan, max_entry=float(price), stop=state.held.stop)
            qty = size_order(plan, equity, month_start, 1.0, float(price), cash, None, p)
            if qty <= 0:
                continue
            orders.append(self._order("buy", t, float(qty), at, token="add"))  # type: ignore[attr-defined]
            cash -= qty * float(price)
        ranked = sorted(ev.entries, key=lambda t: (-picked.get(t, 0.0), t))
        limit_orders = str(p.get("max_fill_policy", "ignore")) == "exit"
        for t in ranked:
            if t not in picked or t in held:
                continue
            if open_count >= int(p["max_positions"]):
                break
            price = prices.get(t)
            if not price or price <= 0:
                continue
            a = ev.entries[t]
            qty = size_order(
                a.plan, equity, month_start, a.multiplier, float(price), cash, a.adv_dollars, p
            )
            if qty <= 0:
                continue
            assert ev.sectors is not None
            check = portfolio_check(
                a.plan,
                qty,
                outcomes,
                self._pb_ledger,
                equity,
                at,
                p,
                ev.sectors,
                ticker=t,
                positions=held,
            )
            if check.state == "fail":
                _log.info("investments_swing.portfolio_block", ticker=t, note=check.note)
                continue
            order = self._order("buy", t, float(qty), at)  # type: ignore[attr-defined]
            context = dict(a.context)
            context["portfolio_check"] = {"state": check.state, "note": check.note}
            limit = a.plan.max_entry if limit_orders and math.isfinite(a.plan.max_entry) else None
            from dataclasses import replace as _replace

            order = _replace(
                order,
                order_type="limit" if limit is not None else "market",
                limit_price=limit,
                decision_price=float(price),
                decided_at=at,
                decision_context=context,
            )
            orders.append(order)
            cash -= qty * float(limit if limit is not None else price)
            open_count += 1
            self._pb_pending[t] = (float(limit if limit is not None else price), a.plan.stop, at)
            outcomes[t] = ev.states[t]
        return orders

    def _pb_settle_pending(self, held: Mapping[str, float]) -> None:
        """Record in the risk ledger the buys the portfolio now holds; a
        limit that never filled is dropped (design 4.3, ``RiskLedger``)."""
        for t, (price, stop, at) in list(self._pb_pending.items()):
            qty = held.get(t, 0.0)
            if qty > 0:
                self._pb_ledger.record_buy(t, qty, price, stop, at)
            del self._pb_pending[t]

    # ---- features -------------------------------------------------------------------

    def _pb_features(self, ticker: str, as_of: Any, lake: Any) -> dict[str, float]:
        from stonks.strategies.examples._swing_setups import setup_classes

        found = self._pb_ticker_states([ticker], as_of, lake).get(ticker)
        if found is None:
            return {}
        o = found.outcome
        values: dict[str, float] = {
            "signal": 1.0 if o.long else 0.0,
            "bars_held": float(o.bars_held),
        }
        if found.rs_return is not None:
            values["rs_weighted_return"] = found.rs_return
        ids = [c.id for c in setup_classes()]
        if o.held is not None and o.long:
            plan = o.held.plan
            values.update(
                branch=float(ids.index(plan.setup)) if plan.setup in ids else -1.0,
                entry=o.held.fill,
                stop=o.held.stop,
                target=plan.targets[0] if plan.targets else math.nan,
                max_entry=plan.max_entry,
                partial_taken=1.0 if o.held.partial_taken else 0.0,
                tranches=float(o.held.tranches),
            )
        return {k: v for k, v in values.items() if math.isfinite(v)}
