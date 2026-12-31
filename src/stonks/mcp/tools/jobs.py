"""Job tools: queue backtests, lab runs and ingests (research data only,
never orders), plus ``wait_for_job``."""

# No ``from __future__ import annotations`` (see common.py).

import time
from typing import Annotated, Any, Literal

import anyio
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from stonks.mcp.curves import without_curves
from stonks.mcp.guards import applied, ingest_cancel_preview
from stonks.mcp.progress import JobProgress
from stonks.mcp.tools.common import (
    JOB,
    JOB_OPEN_WORLD,
    READ,
    AccountCurrency,
    BarInterval,
    Benchmark,
    Confirm,
    CostModelName,
    EmbargoBars,
    Hypothesis,
    IsoDate,
    JobId,
    LabCostModel,
    ObjectiveName,
    Premortem,
    RegisterConfirm,
    RegisterIfPasses,
    RegisterStrategy,
    SamplerName,
    SurvivalPreset,
    SurvivalTestName,
    TestOptions,
    Tickers,
    ToolContext,
    TunerName,
    drop_none,
    iso,
    queue_lab_run,
    returns,
    seg,
)

TERMINAL_JOB_STATUSES = frozenset({"succeeded", "failed", "cancelled", "interrupted"})

#: Stops work (a destructive act), and stopping twice changes nothing.
CANCEL = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
)

#: Typed result route per job kind (``{id}`` is the validated job id). A
#: kind missing here (e.g. studio jobs) reports the job's own ``result``.
RESULT_ROUTES: dict[str, str] = {
    "backtest": "/api/lab/backtests/{id}/result",
    "lab_run": "/api/lab/runs/{id}/result",
    "ingest": "/api/ingest/jobs/{id}/result",
    "tick": "/api/ticks/jobs/{id}/result",
    "signal_ic": "/api/lab/signal-ic/{id}/result",
    "factor_tearsheet": "/api/factors/tearsheets/{id}/result",
    "factor_bench": "/api/factors/bench/{id}/result",
    "factor_rank_test": "/api/factors/rank-tests/{id}/result",
    "factor_values": "/api/factors/values/jobs/{id}/result",
    "screen_run": "/api/screener/jobs/{id}/result",
    "lab_ensure": "/api/lab/ensure/{id}/result",
    "lab_sweep": "/api/lab/sweeps/{id}/result",
    "universe_refresh": "/api/universes/refresh/{id}/result",
    "universe_ensure": "/api/universes/ensure/{id}/result",
    "model_retrain": "/api/model-versions/jobs/{id}/result",
    "lab_verify": "/api/lab/verify/jobs/{id}/result",
    "ideas_recheck": "/api/ideas/recheck/jobs/{id}/result",
    "options_backtest": "/api/options/backtests/{id}/result",
}


Metric = Literal["sharpe", "cagr", "final_return"]


def lean_result(result: Any) -> Any:
    """A result with its curves told by their ends, so the verdict fits the
    result cap, and a rule strategy's summary first."""
    result = without_curves(result)
    if isinstance(result, dict) and isinstance(result.get("summary"), dict):
        return {"summary": result["summary"]} | result
    return result


OptionalTickers = Annotated[
    list[str] | None, Field(description="instrument ids, or give universe_id")
]
UniverseId = Annotated[
    str | None,
    Field(
        pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$",
        description="a stored universe (see list_universes): its point-in-time members, "
        "delisted names included, instead of typed tickers",
    ),
]
EnsureData = Annotated[
    bool,
    Field(
        description="fetch the bars the run needs that the lake lacks first (a lab_ensure "
        "job the run waits for, and its id is ensure_job_id in the result)"
    ),
]
Preflight = Annotated[
    bool | None,
    Field(description="check the data before tuning (missing bars, gaps). Default [lab] preflight"),
]
StrictPreflight = Annotated[
    bool | None,
    Field(description="treat preflight warnings as errors. Default [lab] strict_preflight"),
]


def _need_universe(universe: list[str] | None, universe_id: str | None) -> None:
    if not universe and not universe_id:
        raise ToolError("give universe (tickers) or universe_id")


TunerOptions = Annotated[
    dict[str, Any] | None,
    Field(
        description="settings of the chosen tuner, checked by it (see list_lab_tuners), e.g. "
        '{"grid_size": 7} for grid or {"sampler": "nsga2", "prune": true} for optuna'
    ),
]
FillFrom = Annotated[
    Literal["bars", "trades"],
    Field(
        description="trades: fill from stored trades and quotes where there are some "
        "(intraday intervals only), beside the same test on bars alone"
    ),
]
MinNames = Annotated[int, Field(ge=2, le=1000, description="skip a day with fewer names than this")]


class _Options(BaseModel):
    """Lab-run option block. Unset fields are not sent, so the API's
    request models own the defaults and the bounds."""

    model_config = ConfigDict(extra="forbid")

    def body(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class WalkForwardOptions(_Options):
    """Settings of the ``walk_forward`` survival test."""

    n_splits: int | None = Field(default=None, description="number of folds (default 4)")
    test_days: int | None = Field(
        default=None, description="days per test window; default splits the validation window"
    )
    train_days: int | None = Field(
        default=None, description="days per train window; default all history before it"
    )
    anchored: bool | None = Field(default=None, description="expanding (true) or rolling window")
    metric: Metric | None = Field(default=None, description="statistic scored per test window")
    min_positive_share: float | None = Field(
        default=None, description="share of folds that must score above 0 (0..1)"
    )
    min_mean_score: float | None = Field(default=None, description="mean fold score floor")
    min_wfe: float | None = Field(
        default=None, description="walk-forward efficiency gate, OOS / IS return (default 0.5)"
    )
    matrix: bool | None = Field(
        default=None, description="also run the train x test matrix (default false)"
    )


class McptOptions(_Options):
    """Settings of the ``permutation`` (Monte-Carlo permutation) survival test."""

    n_permutations: int | None = Field(default=None, description="1..1000 (default 200)")
    max_p_value: float | None = Field(default=None, description="pass threshold (default 0.05)")
    metric: Literal["profit_factor", "sharpe", "final_return", "cagr"] | None = None
    retune: bool | Literal["auto"] | None = Field(
        default=None,
        description="re-tune on every permutation: (n + 1) x budget backtests; 'auto' re-tunes "
        "only strategies with a non-trivial fit (the `promotion` preset's default)",
    )
    seed: int | None = None


class HeatmapOptions(_Options):
    """A 2D sweep of two parameters around the tuned set, with the plateau
    verdict on it. Every cell counts as a trial."""

    x: str | None = Field(default=None, description="param across (default: first numeric)")
    y: str | None = Field(default=None, description="param down (default: next numeric)")
    grid_size: int | None = Field(default=None, description="points per axis, 2..15 (default 7)")
    fast: bool | None = Field(
        default=None, description="score cells on the vectorised fast path (default true)"
    )


WalkForward = Annotated[
    WalkForwardOptions | None,
    Field(description="walk_forward test settings; add 'walk_forward' to survival_tests"),
]
Mcpt = Annotated[
    McptOptions | None,
    Field(description="permutation (MCPT) settings; add 'permutation' to survival_tests"),
]
Heatmap = Annotated[
    HeatmapOptions | None,
    Field(description="parameter heatmap around the tuned set (22.5)"),
]


def strategy_ref(
    strategy_id: str | None, class_path: str | None, params: dict[str, Any] | None
) -> dict[str, Any]:
    if (strategy_id is None) == (class_path is None):
        raise ToolError("set exactly one of strategy_id or class_path")
    return drop_none({"strategy_id": strategy_id, "class_path": class_path, "params": params})


def register(t: ToolContext) -> None:
    server = t.server
    max_wait = t.max_wait_seconds

    @server.tool(annotations=JOB)
    async def run_backtest(
        start: IsoDate,
        end: IsoDate,
        universe: OptionalTickers = None,
        universe_id: UniverseId = None,
        strategy_id: Annotated[
            str | None, Field(description="registered strategy id (or use class_path)")
        ] = None,
        class_path: Annotated[
            str | None, Field(description="catalog class path, e.g. pkg.mod:Class")
        ] = None,
        params: Annotated[
            dict[str, Any] | None, Field(description="strategy params (with class_path)")
        ] = None,
        interval: BarInterval = "1d",
        initial_cash: Annotated[
            float, Field(gt=0, description="starting cash of the test")
        ] = 10_000.0,
        threshold: Annotated[
            float,
            Field(
                description="buy only when the expected return is above this fraction (0.01 is 1%)"
            ),
        ] = 0.0,
        rebalance_every_bars: Annotated[
            int, Field(ge=1, description="decide every this many bars (1: every bar)")
        ] = 1,
        slippage_bps: Annotated[
            float, Field(ge=0, description="price lost on every fill, in basis points (100 is 1%)")
        ] = 0.0,
        fee_per_trade: Annotated[
            float, Field(ge=0, description="money taken off per trade, in the test's currency")
        ] = 0.0,
        cost_model: Annotated[
            CostModelName | None,
            Field(
                description="transaction-cost preset (see list_cost_models); replaces "
                "slippage_bps/fee_per_trade. Neither: the configured [backtest.costs]"
            ),
        ] = None,
        benchmark: Benchmark = None,
        account_currency: AccountCurrency = None,
        fill_from: FillFrom = "bars",
    ) -> dict[str, Any]:
        """Queue a backtest of one strategy over typed tickers (universe) or a
        stored universe (universe_id) and a date window. Returns the job. Use
        wait_for_job to get the metrics and equity curve. Simulated only:
        never places real orders."""
        _need_universe(universe, universe_id)
        body = drop_none(
            {
                "strategy": strategy_ref(strategy_id, class_path, params),
                "universe": universe,
                "universe_id": universe_id,
                "start": iso(start),
                "end": iso(end),
                "interval": interval,
                "initial_cash": initial_cash,
                "threshold": threshold,
                "rebalance_every_bars": rebalance_every_bars,
                "slippage_bps": slippage_bps,
                "fee_per_trade": fee_per_trade,
                "cost_model": cost_model,
                "benchmark": benchmark,
                "account_currency": account_currency,
                "fill_from": fill_from,
            }
        )
        return await t.post("/api/lab/backtests", body)

    @server.tool(annotations=JOB)
    async def run_lab(
        class_path: Annotated[str, Field(description="catalog class path to tune")],
        start: IsoDate,
        end: IsoDate,
        universe: OptionalTickers = None,
        universe_id: UniverseId = None,
        ensure_data: EnsureData = False,
        preflight: Preflight = None,
        strict_preflight: StrictPreflight = None,
        survival_tests: Annotated[
            list[SurvivalTestName] | None,
            Field(description="survival suite; server default when omitted"),
        ] = None,
        tuner: TunerName = "random",
        tuner_options: TunerOptions = None,
        sampler: Annotated[
            SamplerName, Field(description="optuna tuner: tpe, nsga2 (Pareto over multi) or random")
        ] = "tpe",
        prune: Annotated[
            bool, Field(description="optuna tuner: stop trials whose fast score trails")
        ] = False,
        objective: ObjectiveName = "sharpe",
        budget: Annotated[int, Field(ge=1, le=1000, description="tuner trials")] = 20,
        train_ratio: Annotated[
            float,
            Field(
                gt=0,
                lt=1,
                description="share of the window used for tuning (0.7: the last 30% is held back)",
            ),
        ] = 0.7,
        interval: BarInterval = "1d",
        seed: Annotated[
            int, Field(description="random seed: the same seed gives the same run")
        ] = 0,
        register_strategy: RegisterStrategy = False,
        register_if_passes: RegisterIfPasses = False,
        confirm: RegisterConfirm = False,
        preset: SurvivalPreset = None,
        cost_model: LabCostModel = None,
        hypothesis: Hypothesis = None,
        premortem: Premortem = None,
        walk_forward: WalkForward = None,
        mcpt: Mcpt = None,
        test_options: TestOptions = None,
        benchmark: Benchmark = None,
        account_currency: AccountCurrency = None,
        embargo_bars: EmbargoBars = None,
        heatmap: Heatmap = None,
    ) -> dict[str, Any]:
        """Queue a lab run: tune a strategy class, fit, run the survival suite and
        give a pass/fail verdict. Returns the job; use wait_for_job for the result.
        Every run and trial is recorded in the trial ledger (with the hypothesis).
        Give typed tickers (universe) or a stored universe (universe_id), and
        ensure_data=true to fetch missing bars first.
        Registering (register_strategy, or register_if_passes to register only a
        passing run) needs confirm=true (preview otherwise)."""
        _need_universe(universe, universe_id)
        body = drop_none(
            {
                "strategy": {"class_path": class_path},
                "universe": universe,
                "universe_id": universe_id,
                "ensure_data": ensure_data or None,
                "preflight": preflight,
                "strict_preflight": strict_preflight,
                "start": iso(start),
                "end": iso(end),
                "survival_tests": survival_tests,
                "tuner": tuner,
                "tuner_options": tuner_options,
                "sampler": sampler if tuner == "optuna" else None,
                "prune": prune or None,
                "objective": objective,
                "budget": budget,
                "train_ratio": train_ratio,
                "interval": interval,
                "seed": seed,
                "register_strategy": register_strategy,
                "register_if_passes": register_if_passes or None,
                "preset": preset,
                "cost_model": cost_model,
                "hypothesis": hypothesis,
                "premortem": premortem,
                "walk_forward": walk_forward.body() if walk_forward else None,
                "mcpt": mcpt.body() if mcpt else None,
                "test_options": test_options,
                "benchmark": benchmark,
                "account_currency": account_currency,
                "embargo_bars": embargo_bars,
                "heatmap": heatmap.body() if heatmap else None,
            }
        )
        return await queue_lab_run(t, "/api/lab/runs", body, confirm)

    @server.tool(annotations=JOB)
    async def run_sweep(
        start: IsoDate,
        end: IsoDate,
        universe: OptionalTickers = None,
        universe_id: UniverseId = None,
        strategies: Annotated[
            list[str] | None,
            Field(
                max_length=200,
                description="strategy ids (e.g. momentum), class names or module:Class. "
                "default every catalogued strategy",
            ),
        ] = None,
        exclude: Annotated[
            list[str] | None, Field(max_length=200, description="strategies to leave out")
        ] = None,
        preset: SurvivalPreset = None,
        survival_tests: Annotated[
            list[SurvivalTestName] | None,
            Field(description="survival suite for every strategy, the server default when omitted"),
        ] = None,
        tuner: TunerName = "random",
        tuner_options: TunerOptions = None,
        objective: ObjectiveName = "sharpe",
        budget: Annotated[int, Field(ge=1, le=1000, description="tuner trials each")] = 20,
        train_ratio: Annotated[
            float,
            Field(
                gt=0,
                lt=1,
                description="share of the window used for tuning (0.7: the last 30% is held back)",
            ),
        ] = 0.7,
        interval: BarInterval = "1d",
        seed: Annotated[
            int, Field(description="random seed: the same seed gives the same run")
        ] = 0,
        cost_model: LabCostModel = None,
        benchmark: Benchmark = None,
        account_currency: AccountCurrency = None,
        embargo_bars: EmbargoBars = None,
        preflight: Preflight = None,
        strict_preflight: StrictPreflight = None,
        hypothesis: Hypothesis = None,
        premortem: Premortem = None,
        walk_forward: WalkForward = None,
        mcpt: Mcpt = None,
        test_options: TestOptions = None,
        heatmap: Heatmap = None,
    ) -> dict[str, Any]:
        """Queue a sweep: a lab run of every strategy (or the ones named) on
        the same tickers or stored universe and window, ranked best first.
        A strategy with a ticker parameter runs once per ticker. Returns the
        job, and wait_for_job gives the ranked rows. Every trial is counted in
        the trial ledger. A sweep never registers a strategy: register the
        one you like with run_lab."""
        _need_universe(universe, universe_id)
        body = drop_none(
            {
                "universe": universe,
                "universe_id": universe_id,
                "strategies": strategies,
                "exclude": exclude,
                "start": iso(start),
                "end": iso(end),
                "preset": preset,
                "survival_tests": survival_tests,
                "tuner": tuner,
                "tuner_options": tuner_options,
                "objective": objective,
                "budget": budget,
                "train_ratio": train_ratio,
                "interval": interval,
                "seed": seed,
                "cost_model": cost_model,
                "benchmark": benchmark,
                "account_currency": account_currency,
                "embargo_bars": embargo_bars,
                "preflight": preflight,
                "strict_preflight": strict_preflight,
                "hypothesis": hypothesis,
                "premortem": premortem,
                "walk_forward": walk_forward.body() if walk_forward else None,
                "mcpt": mcpt.body() if mcpt else None,
                "test_options": test_options,
                "heatmap": heatmap.body() if heatmap else None,
            }
        )
        return await t.post("/api/lab/sweeps", body)

    @server.tool(annotations=CANCEL)
    async def cancel_job(job_id: JobId) -> dict[str, Any]:
        """Stop one of your background jobs: a queued job never starts, a
        running lab run stops at its next trial and a running data update after
        the ticker in flight (both end cancelled). Other running jobs cannot
        be interrupted (409). Trading runs and data updates need an admin; for a
        data update, cancel_ingest previews first."""
        return await t.post(f"/api/jobs/{seg(job_id)}/cancel")

    @server.tool(annotations=JOB)
    async def run_signal_ic(
        universe: Tickers,
        start: IsoDate,
        end: IsoDate,
        strategy_id: Annotated[
            str | None, Field(description="registered strategy id (or use class_path)")
        ] = None,
        class_path: Annotated[
            str | None, Field(description="catalog class path, e.g. pkg.mod:Class")
        ] = None,
        params: Annotated[
            dict[str, Any] | None, Field(description="strategy params (with class_path)")
        ] = None,
        interval: BarInterval = "1d",
        horizons: Annotated[
            list[int] | None,
            Field(description="forward-return horizons in bars; default [1, 5, 21]"),
        ] = None,
        every_bars: Annotated[int, Field(ge=1, description="score every N bars")] = 5,
        n_quantiles: Annotated[
            int,
            Field(
                ge=2, le=20, description="how many equal groups to split the ranked tickers into"
            ),
        ] = 5,
        min_names: MinNames = 5,
    ) -> dict[str, Any]:
        """Queue a signal IC analysis: does the strategy's estimate_return rank
        future returns across the universe? Reports mean IC, ICIR, HAC t-stat
        and quantile spread per horizon, plus turnover and the IC estimate.
        Needs at least 10 tickers (else n/a). Returns the job; use wait_for_job
        for the result. Research only: writes nothing."""
        body = drop_none(
            {
                "strategy": strategy_ref(strategy_id, class_path, params),
                "universe": universe,
                "start": iso(start),
                "end": iso(end),
                "interval": interval,
                "horizons": horizons,
                "every_bars": every_bars,
                "n_quantiles": n_quantiles,
                "min_names": min_names,
            }
        )
        return await t.post("/api/lab/signal-ic", body)

    @server.tool(annotations=JOB)
    async def verify_lab_results(
        targets: Annotated[
            list[str] | None,
            Field(description="lab run ids or strategy ids (default: every active strategy)"),
        ] = None,
        tolerance: Annotated[
            float | None,
            Field(ge=0.0, description="allowed score drift (default [lab.verify] tolerance)"),
        ] = None,
        on_snapshot: Annotated[
            bool, Field(description="rescore strategies on the data kept with them, not today's")
        ] = False,
        suite: Annotated[
            bool,
            Field(
                description="also rerun every survival test and list those whose result changed (slow)"
            ),
        ] = False,
    ) -> dict[str, Any]:
        """Queue a rerun of lab results from their stored manifests: per
        target the stored and rerun objective score, whether it moved beyond
        the tolerance, and the tickers whose bars or corporate actions changed
        since (vendor restatements). Returns the job; use wait_for_job for the
        result. Research only: writes nothing."""
        body = drop_none(
            {
                "targets": targets,
                "tolerance": tolerance,
                "on_snapshot": on_snapshot or None,
                "suite": suite or None,
            }
        )
        return await t.post("/api/lab/verify", body)

    @server.tool(annotations=JOB_OPEN_WORLD)
    async def run_ingest(
        kind: Annotated[
            Literal[
                "prices",
                "intraday",
                "fundamentals",
                "metadata",
                "borrow",
                "options",
                "funds",
                "macro",
                "tvl",
                "fx",
                "filings",
                "insiders",
                "holdings",
                "facts",
                "aggregate",
                "all_intervals",
                "europe",
                "statement_audit",
                "stream_final",
                "estimates",
            ],
            Field(
                description="what to update (see above); prices are daily bars, metadata is profiles, splits, dividends and news"
            ),
        ],
        source: Annotated[
            Literal["eodhd", "yahoo", "defillama"] | None,
            Field(description="data source; the default one when left out (see list_sources)"),
        ] = None,
        tickers: Annotated[
            list[str] | None, Field(description="instrument ids; or use exchange")
        ] = None,
        exchange: Annotated[str | None, Field(description="update a whole exchange")] = None,
        since: Annotated[
            IsoDate | None,
            Field(description="YYYY-MM-DD; first day to fetch; default what is missing"),
        ] = None,
        until: Annotated[
            IsoDate | None, Field(description="YYYY-MM-DD; last day to fetch; default today")
        ] = None,
        interval: Annotated[
            str | None,
            Field(description="for intraday, e.g. 5m; for aggregate the stored interval"),
        ] = None,
        parts: Annotated[
            list[
                Literal[
                    "profile",
                    "dividends",
                    "splits",
                    "market_cap",
                    "news",
                    "sentiment",
                    "insiders",
                ]
            ]
            | None,
            Field(description="for metadata: only these parts; every part when left out"),
        ] = None,
        markets: Annotated[
            list[str] | None,
            Field(description="for borrow: IBKR short stock markets, e.g. usa"),
        ] = None,
        countries: Annotated[
            list[str] | None, Field(description="for macro: ISO alpha-3 codes, e.g. USA")
        ] = None,
        indicators: Annotated[
            list[str] | None,
            Field(description="for macro: series keys; default GDP, or ['all']"),
        ] = None,
        chains: Annotated[
            list[str] | None, Field(description="for tvl: chain names, e.g. ethereum")
        ] = None,
        pairs: Annotated[
            list[str] | None, Field(description="for fx: currency pairs, e.g. EURUSD")
        ] = None,
        filers: Annotated[
            list[str] | None, Field(description="for holdings: managers' numeric CIKs")
        ] = None,
        target_interval: Annotated[
            str | None, Field(description="for aggregate: the coarser interval, e.g. 4h")
        ] = None,
        intraday_since: Annotated[
            IsoDate | None, Field(description="for all_intervals: first day of intraday bars")
        ] = None,
        max_expiry_days: Annotated[
            int | None,
            Field(description="for options: keep contracts that expire within this many days"),
        ] = None,
        strike_band: Annotated[
            float | None,
            Field(description="for options: keep strikes within this share of spot, e.g. 0.3"),
        ] = None,
        reason: Annotated[
            str | None,
            Field(description="why, kept in the audit log; a person has to give one"),
        ] = None,
    ) -> dict[str, Any]:
        """Queue a market-data update into the lake from the configured vendor,
        or from ``source``. ``borrow`` pulls daily stock borrow rates. ``options`` stores the day's option chains of ``tickers``, or of every held and watched underlying. ``macro``, ``tvl`` and ``fx`` pull series, ``funds`` the holdings lists of ``tickers`` or of every held fund, ``filings``, ``insiders``, ``holdings`` and ``facts`` (statement figures as filed) SEC EDGAR data. ``aggregate``, ``all_intervals`` and ``statement_audit`` work on stored data. ``stream_final`` puts the vendor's final minute bars in place of the streamed ones. ``estimates`` refreshes the analyst estimates of ``tickers``, or of the index stocks due this week. Returns
        the job; use wait_for_job for the outcome."""
        body = drop_none(
            {
                "kind": kind,
                "source": source,
                "tickers": tickers,
                "exchange": exchange,
                "since": iso(since),
                "until": iso(until),
                "interval": interval,
                "parts": parts,
                "markets": markets,
                "countries": countries,
                "indicators": indicators,
                "chains": chains,
                "pairs": pairs,
                "filers": filers,
                "target_interval": target_interval,
                "intraday_since": iso(intraday_since),
                "max_expiry_days": max_expiry_days,
                "strike_band": strike_band,
                "reason": reason,
            }
        )
        return await t.post("/api/ingest/runs", body)

    @server.tool(annotations=CANCEL)
    async def cancel_ingest(job_id: JobId, confirm: Confirm = False) -> dict[str, Any]:
        """Cancel a data update job: a queued one never runs, a running one stops
        once the ticker in flight is stored (the tickers before it stay).
        Needs an admin; the cancel is audited. Without confirm=true returns
        a preview (status, kind, ticker count) and changes nothing."""
        if not confirm:
            return ingest_cancel_preview(await t.get(f"/api/jobs/{seg(job_id)}"))
        job = await t.post(f"/api/ingest/jobs/{seg(job_id)}/cancel")
        return applied(job=job)

    @server.tool(annotations=READ)
    @returns(
        timed_out={"type": "boolean", "description": "true: the job still runs"},
        job={
            "type": "object",
            "description": "the job as get_job shows it, without its own result once "
            "`result` holds it",
        },
        result={"description": "the finished job's typed result, else null"},
    )
    async def wait_for_job(
        ctx: Context,
        job_id: JobId,
        timeout_seconds: Annotated[
            float, Field(gt=0, description=f"give up after this long (max {max_wait:g})")
        ] = 120.0,
        poll_seconds: Annotated[
            float, Field(ge=0.05, le=30, description="seconds between two checks of the job")
        ] = 1.0,
    ) -> dict[str, Any]:
        """Poll a job until it finishes or the timeout passes. Returns
        {"timed_out": bool, "job": {...}, "result": {...} | null}: once the job
        succeeded, "result" is its typed result (BacktestResult, LabRunView,
        SignalICView, data update or trading run result); otherwise null and the
        job carries its error. A curve in it is given as its first point, last
        point and count. Sends progress while it waits when the client asks for it.
        Cancelling this call stops the wait, not the job (cancel_job does)."""
        jid = seg(job_id)
        progress = JobProgress(ctx)
        deadline = time.monotonic() + min(timeout_seconds, max_wait)
        while True:
            job = await t.get(f"/api/jobs/{jid}")
            if job.get("status") in TERMINAL_JOB_STATUSES:
                result = lean_result(await typed_result(jid, job))
                if result is not None:
                    # once, as the typed result
                    job = {k: v for k, v in job.items() if k != "result"}
                return {"timed_out": False, "job": job, "result": result}
            await progress.update(job)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"timed_out": True, "job": job, "result": None}
            await anyio.sleep(min(poll_seconds, remaining))

    async def typed_result(jid: str, job: dict[str, Any]) -> Any:
        if job.get("status") != "succeeded":
            return None
        route = RESULT_ROUTES.get(str(job.get("kind")))
        if route is None:
            return job.get("result")
        return await t.get(route.format(id=jid))
