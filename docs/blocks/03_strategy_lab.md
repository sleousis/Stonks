# Block 3: Strategy lab

## Purpose

Turn a strategy class into a tuned, fitted instance that has survived a suite of tests, and only then register it. Every part is strategy-agnostic: a new strategy needs no change to the tuners, objectives or survival tests, and a new test needs no change to any strategy.

The rules behind the tests are in [principles.md](../principles.md). The list of strategies is in [strategies/README.md](../strategies/README.md).

## Module layout

```
src/stonks/lab/
├── runner.py        # preflight, pre-register, tune, fit, survival suite, verdict
├── preflight.py     # data checks before a run (BL-37)
├── universe.py      # point-in-time universes: id, list or rule (BL-37)
├── catalog.py       # every strategy `stonks lab run` can name
├── dataset.py       # LabDataset: train / validation windows, embargo
├── objectives.py    # objective registry: sharpe, cagr, final_return, sortino, calmar, sharpe_dd, multi
├── tuning/          # registry.py, grid.py, random.py, optuna.py, prescreen.py, tune_and_fit in base.py
├── plugins.py       # stonks.* entry points from outside packages
├── heatmap.py       # 2D parameter sweeps around the tuned set
├── trials.py        # trial ledger: lab_runs, lab_trials
├── data_sources.py  # the data sources and quarantine count in the manifest
├── manifest.py      # reproducibility manifest (code identity, config hash, data fingerprint, recipe)
├── parallel.py      # the one spawn process pool (tuning, sweeps, reruns)
├── lake_copy.py     # read-only snapshot lakes for workers
├── backtesting.py   # backtest helpers shared by the lab and the API
├── signal_eval.py   # IC analysis of a strategy's scores
└── survival/        # one module per survival test + registry.py
src/stonks/backtest/ # engine, simulated broker, fills, costs, trades, metrics, benchmark
src/stonks/stats/    # PSR, deflated Sharpe, MinTRL, bootstrap, HAC, CSCV/PBO, FDR
```

## The `Strategy` protocol

```python
class Strategy(Protocol):
    id: str
    @classmethod
    def parameter_spec(cls) -> ParamSpace: ...
    def __init__(self, params: Params) -> None: ...
    def extract_features(self, ticker, as_of, lake) -> Features: ...
    def fit(self, dataset) -> None: ...                       # optional
    def estimate_return(self, ticker, as_of, lake) -> float | None: ...
    def decide(self, my_picks, portfolio, prices, as_of) -> list[Order]: ...
    def save(self, path: Path) -> None: ...
    @classmethod
    def load(cls, path: Path) -> Strategy: ...
```

- `BaseStrategy` gives defaults: no features, no-op `fit`, and `save` / `load` of `params.json` and `meta.json`.
- `estimate_return` returns `None` for "no opinion", and a name you hold may then be sold. When it cannot answer (no data it needs, a model that is not there), it must raise. An error holds the position, on that ticker in a backtest and in the daily run alike (REQ-STRAT-XC-1).
- `ParameterSpec(tunable=False)` marks params the tuner must leave alone.
- Feature knobs (lookbacks, smoothing) are normal parameters, so tuning covers them.
- Strategies also declare `applicable_asset_classes` and metadata (hypothesis, family, label horizon, required history).
- A strategy sees a bar only after it closes. In an intraday run a daily bar stays hidden during its own session. The engine declares its bar length with `strategies._common.decision_interval`.
- `label_horizon_bars` and `required_history_bars` follow the params, so the embargo covers the horizon the tuner picked.
- `RegimeFilter` clamps `k` to its number of conditions. `ma_crossover` tunes `fast` from 2 to 25 and `slow` from 26 to 200, so every corner of a tunable space constructs.
- A strategy that reads a ticker it does not trade (a reference market, an index filter, a regime condition) names it in `data_tickers()`. Wrappers add their inner strategy's data tickers, label horizon and required history to their own.
- A strategy that ranks many names reads them with `lake.bar_tickers(...)`. It gets the names of its run: the universe, its data tickers and the benchmark, in the lab and in production alike (REQ-PORT-TICK-25). It never gets the whole lake.

Every backtest and lab run also records where its time went (`timing` on the result, `core/timing.py`): reading, scoring, building orders, filling, reporting and everything else. The console and the CLI name the slowest part first. Seconds of worker processes add up, so the total is work, not how long you waited (REQ-LEAD-SPEED-6).

## Tuners and objectives

- Tuners: `grid`, `random`, `optuna` and `prescreen` (`--tuner`). A tuner reads only the `ParamSpace`.
- Tuners and objectives are registries. A tuner is a class with `@register_tuner("name")` in a `lab/tuning/` module, and an `Options` model for what `tuner_options` (`--tuner-options JSON`) may set. An objective is a class with `@register_objective("name", cv=...)`. The API, CLI, MCP and console read the names from the registries (`GET /api/lab/tuners`, `GET /api/lab/objectives`, `stonks lab tuners`, `stonks lab objectives`). Outside packages add more through entry points, see [strategies](../strategies/README.md#add-your-own).
- `grid` tries every setting when the grid fits the budget. A larger grid gets a seeded sample of `budget` settings, and the run says so (`search_note` on the result, printed by the CLI and shown in the console). With `tuner_options.oversize = "refuse"` such a grid is refused before it is queued, naming the grid size and the budget (REQ-LAB-TUNE-10).
- `prescreen` scores a large grid with the vectorised fast path, then runs the full backtest on the best `budget` sets (see [fast path](#fast-path)). A strategy without the fast path gets the plain grid.
- `optuna` is Bayesian search. Optuna stays inside `lab/tuning/optuna.py`, behind the `Tuner` seam. It asks for trials in fixed batches and our process pool runs them, so the result is the same for any worker count and the same seed gives the same trials.
- `--sampler` (or `tuner_options.sampler`) picks how optuna searches: `tpe` (default), `nsga2` (a Pareto search over the parts of the `multi` objective) or `random`.
- `--prune` lets optuna stop a trial early when its fast vectorised score trails the others. Only strategies with the fast path can be pruned. A pruned trial still counts in the trial ledger (P2).
- Objectives (`--objective`): `sharpe` (default), `cagr`, `final_return`, `sortino`, `calmar`, `sharpe_dd` (Sharpe less twice the max drawdown) and `multi` (Sharpe plus half the Calmar less the max drawdown). `cv_sharpe`, `cv_cagr` and `cv_final_return` score on purged folds.
- `lab.cv.CVObjective(inner, folds=5)` wraps any of them: it scores a strategy on purged folds of the train window, each fold fitted on the others, so a tuner stops picking on in-sample fit (BL-45). The `cv_*` objectives are this wrapper.
- Trials run in parallel on `[lab.parallel] max_workers` processes (0 = every core). Results do not depend on the worker count. The setting caps every pool in the run, survival tests too (`lab.parallel.run_max_workers`).
- Each trial reaches the trial ledger as it finishes (`lab.tuning.base.trial_sink`), with its seed. A search where every trial failed raises `TuningFailed` and the run ends as `error`.
- Each ledger run records who or what started it in `lab_runs.started_by`: `user:<id>` for a person's job, `cli`, `scheduler` for a job nobody owns, `assistant:<session>` for a research session, and `worker:<id>` for a lab worker's job with no owner (REQ-LAB-LEDG-10). The ledger API shows it to admins only (`started_by`, with `started_by_name` naming the person), so misuse of shared compute can be traced while traders never see who ran what (REQ-LAB-ROLE-8, REQ-LAB-ROLE-6).
- Disabling an account cancels that person's queued lab jobs (backtests, lab runs, sweeps, verify, signal IC, Studio tests, factor tear sheets) with an audit row `lab.jobs.cancel_disabled`. A running one finishes, and its result is then readable by admins only, since the person can no longer sign in. Its ledger run stays in the shared ledger like every run, because every trial counts (P2) (REQ-LAB-ROLE-11).
- Per-trial returns live in `<artifacts>/_trials/<run_id>.npz` for as long as the ledger run. `stonks backup` copies them with the artifacts. A missing or damaged file makes PBO and data snooping fail with "insufficient data", never crash (REQ-LAB-LEDG-11).
- Worker snapshots and the permuted, perturbed and noise lakes of the survival tests copy every ticker a run reads: the universe, `LabDataset.reference_tickers` (filled from the strategy's `data_tickers()`) and the benchmark ticker. See `lab.dataset.data_tickers`. References are permuted together with the universe. Series of the whole market (`macro_indicators`, `economic_events`, `treasury_rates`, `defi_tvl`) are copied only when the strategy declares them in `data_tables`, or when it did not come with Stonks. A copy without one has no such table, so a read of it fails instead of looking empty (`lab.lake_copy.unread_tables`).

### Fast path

A strategy can give `target_positions(closes, params)`: its target weights for every bar at once, with no look-ahead. `momentum`, `ma_crossover`, `donchian_breakout`, `ewmac_trend` and `tsmom` have it. The lab uses it to screen trials, to prune them and to fill heatmaps. Parity tests check it against the event engine.

### Parameter heatmaps

`--heatmap x,y` (or `--heatmap auto`) sweeps two parameters around the tuned set after tuning. The other parameters stay at their tuned values.

- `--heatmap-grid N` sets the points per axis (2 to 15, default 7). The tuned value is always on the axis.
- Cells use the fast path when the strategy has one. `--heatmap-full` scores them with full backtests instead.
- Every cell counts as a trial before the survival suite runs (P2). The winner is still the tuner's pick.
- The `plateau` test's verdict and its neighbourhood are drawn on the map.
- The map is in the run result, the JSON output, the artifact's `meta.json` and the strategy's tear sheet (`stonks report --backtest <id>`). The CLI prints it as a grid.
- The API and the MCP `run_lab` tool take it as `heatmap: {x, y, grid_size, fast}`.

```bash
uv run stonks lab run ma_crossover --tickers AAPL.US --start 2023-01-01 --end 2025-01-01 \
  --tuner optuna --objective calmar --prune --heatmap fast,slow --tests plateau
```

## Survival tests

A test is one module in `lab/survival/` with an `id` and a `run` method; `survival/registry.py` finds it. A test that raises is reported as failed with a note that starts with `error:`, and the other tests still run and report (REQ-LAB-RUN-9). There are 24:

| Id | Checks |
|----|--------|
| `oos` | Out-of-sample result on the validation window (PSR gate, minimum trades) |
| `period_stability` | Works in each sub-period, not one lucky stretch |
| `perturbation` | Holds up when prices and parameters get small noise |
| `drift` | Feature distributions did not shift (PSI) |
| `walk_forward` | Rolling tune and test windows, walk-forward efficiency |
| `deflated_sharpe` | Sharpe still significant after counting every trial |
| `data_snooping` | The best trial beats cash after White's Reality Check, Hansen's SPA and Romano-Wolf over the trial family (roadmap 23.9) |
| `pbo` | Probability of backtest overfitting (CSCV) |
| `mc_trades` | Monte Carlo over the trade sequence |
| `cost_stress` | Survives doubled costs and a speed limit |
| `plateau` | Neighbouring parameters score nearly as well |
| `cross_instrument` | Works on other instruments too |
| `benchmark_relative` | Beats the benchmark after beta |
| `mcpt` | Real score beats scores on shuffled bars |
| `walk_forward_mcpt` | Permutation test inside walk-forward |
| `runs_test` | Wins and losses do not cluster abnormally |
| `signal_ic` | Scores rank future returns (informational) |
| `event_study` | Entries beat baseline drift |
| `vs_random` | Beats random entries with the same exposure |
| `cpcv` | Combinatorial purged CV: most backtest paths of models that never saw their data are positive (BL-45) |
| `crisis` | Drawdown in each named crisis window stays within 1.5x the benchmark's (BL-48) |
| `stress` | 5th-percentile Sharpe and 95th-percentile drawdown over 200 simulated validation windows (BL-48) |
| `lookahead` | Signals stay the same when the data after each decision is cut away and the decision is made again (no look-ahead, P12, no random results). Also reports how much the signals move with only `warmup_bars` of history |

Presets (`--preset`):

| Preset | Tests |
|--------|-------|
| `quick` (default; `--register` defaults to `promotion`) | `oos`, `lookahead`, `period_stability` |
| `standard` | `quick` plus `perturbation`, `walk_forward`, `deflated_sharpe`, `cost_stress` |
| `promotion` | `oos`, `lookahead`, `walk_forward`, `deflated_sharpe`, `pbo`, `mc_trades`, `cost_stress`, `plateau`, `cross_instrument`, `benchmark_relative`, `mcpt` (200 permutations), `event_study`, `vs_random`, `cpcv`, `crisis`, `data_snooping`, `pool_correlation` |

`--tests a,b,c` picks tests by id instead. `--test-option` passes options to one test.

No evidence is never a pass:

- An empty suite fails.
- `benchmark_relative`, `runs_test`, `cross_instrument`, `vs_random`, `walk_forward`, `walk_forward_mcpt` and `mcpt` fail with "insufficient data" when they have no trades, too few bars, too few tickers or runs, or no finite score.
- `benchmark_relative` needs at least one trade, 20 bars and some tracking error.
- `cross_instrument` fails with fewer than `min_tickers` names. The promotion preset adds 3 held-out tickers from the lake: same asset class and exchange as the universe, enough bars for the strategy's warm-up, and the closest traded value before the validation window. The notes of the report name them.
- `pool_correlation` (P17) backtests every active strategy on the same window and fails a candidate whose daily returns correlate above 0.7 with one of them, unless its IR is at least 10% better. An empty pool passes. The lab compares against its own registry.
- `vs_random` needs at least half of its noise runs, and never fewer than 5.
- `event_study` counts only entries with a forward return at the holding horizon.
- `lookahead` fails when it finds no day with a signal.

### The look-ahead check

The engine hands a strategy a point-in-time view, but a strategy can still peek: it can keep the raw lake from `fit`, reach the lake behind the view, or learn future prices while fitting. `lookahead` catches this from the outside, for Studio rules and Python strategies alike:

1. It picks `n_cuts` decision days (default 8) spread over the validation window, never its last bar, because there is often no later data to hide there. When none of them has a signal it searches up to 500 bars of the window for days that do.
2. On each day it scores every universe ticker twice, each time with a fresh copy of the strategy: once on the whole lake, once on an in-memory copy that holds only what was known at that decision. Strategies with their own `fit` are fitted on each lake. `fitted_cuts` caps their days, because each day trains them twice. Their days always come after the training data, also on the full window.
3. Any signal that differs fails the test (`max_mismatch_share`, default 0).

**Random results.** Every decision is made twice, so an unseeded model or a coin flip shows as a difference too. When there is one, the test asks again on the whole lake, up to three times. If the answer changes with nothing removed, the note says "Random results" and asks for a fixed seed. Random results always fail, whatever `max_mismatch_share` allows.

**Warm-up.** On each day it also keeps only the last `warmup_bars` bars (default 250, or the strategy's `required_history_bars` when longer) and scores again. A signal that moves by more than `warmup_tolerance` (0.1%) means results depend on where the data starts. It is reported for information unless `max_warmup_share` is set.

**What it copies.** The first copy leaves out bars finer than the decision interval and a few very large tables the strategy does not declare. If a signal differs there, the test runs again on a full copy before it says anything.

Every preset runs it, with 3 days and 2 for a strategy that learns, so a lab run always has it. The added time is in [capacity.md](../capacity.md#lab). A run with `--tests` runs only the tests you name. A strategy registered before this needs a new full run before the approval check passes.

Other rules:

- `perturbation` compares per-bar returns, not equity levels. The level correlation is still reported. The noise is drawn per ticker on the bars of the run's own interval, so minute bars in the lake, or one more ticker, change no draw.
- `drift` ignores NaN feature values and reports their share as `nan_share`.
- IC standard errors keep gaps in the date calendar.
- The suite runs `walk_forward` first, so `mc_trades` always scores the stitched trades. Reports keep the order you asked for.
- The trial matrix is indexed by date.

### Data snooping (roadmap 23.9)

A search that tries many settings finds a good-looking one by luck. `deflated_sharpe` corrects the Sharpe ratio for the number of trials. `data_snooping` tests the trials directly, as a bootstrap over their per-bar returns (`stats/data_snooping.py`):

- White's Reality Check: can the best trial's mean return be luck, given every trial tried?
- Hansen's SPA: the same question, less hurt by bad trials that cannot win. The test passes when its p-value is at most `max_p` (0.05).
- Romano-Wolf step-down: which trials beat cash while the chance of any false find stays at `max_p`. The report says how many it rejects and whether the selected trial is one of them.

Every lab result also shows a haircut Sharpe next to the raw validation Sharpe (`haircut_sharpe` on the run result and in the stored outcome, REQ-LAB-SURV-15, P3). It is Harvey and Liu's haircut with the Bonferroni adjustment (`stats/sharpe.py` `haircut_sharpe`): the Sharpe's t-statistic over the validation span gives a p-value, which is multiplied by the class's trial count from the ledger and turned back into a Sharpe. It is shown, not judged: the suite's tests still decide the verdict.

The trial family is the run's own trials plus every run of the same research family. Other runs' trials are lined up on the run's bars by date, and a missing bar counts as cash. The bootstrap is a stationary block bootstrap (mean block 10 bars) with a fixed seed. Fewer than `min_trials` usable trials fails for lack of data.

### Lab verify (roadmap 23.9)

`stonks lab verify [RUN_OR_STRATEGY ...]` reruns a stored lab result from its manifest and says whether it still holds (P2, P12):

1. It recomputes the data fingerprint over the same tickers, window, interval and lake tables, and names the tickers whose bars, corporate actions or statement versions changed since. Restated statements are listed apart (`restated_tickers`), and so are changed tables (`changed_tables`).
2. It says whether the lake was restored from a backup after the run (`restored_since_run`), or had been when the run read it (`run_on_restored_lake`), because a restore puts older data back.
3. It compares the config hash and the code identity with today's. That is the git sha, or the source hash when the deploy has no `.git`. A code change is said first, with both identities ("Code changed since this run: <sha> to <sha>"), and the run is still rescored (REQ-LAB-REPRO-10).
4. For a run on a stored universe it compares the membership spans the manifest kept for the window with today's, and names the tickers whose spans changed (`universe_changed`, REQ-UNIV-SET-19). A span that moved with the same tickers shows too.
5. It takes the trial the tuner chose (`lab_runs.best_trial_index`). A heatmap cell that scored higher is never picked. An old run without that column falls back to the best tuner trial.
6. It rebuilds the run's dataset from the manifest: windows, costs, lots, shorting, the fill model and settlement, construction, benchmark and embargo. An old manifest without the `backtest` block takes what it lacks from today's settings.
7. It scores the trial's params with the run's objective on the train window, seeded with the trial's own seed (`lab_trials.seed`), and compares with the stored score.
8. With `--suite` (request `suite`) it also reruns the whole survival suite from the manifest's recipe on the chosen settings: each test with its stored options and seed, the re-tuning tests with the run's tuner, objective, budget and pinned params, and the tests that judge the search with the run's trials and the class's trial count as it stood when the run started, so later runs do not count against it. It lists each test with its stored and current pass or fail (`suite`, `suite_changed`). A test that cannot be rebuilt, or a run that kept no test results (`lab_run_results`), is listed with a note instead (REQ-LAB-REPRO-8, P46). It is slow, since every test runs again.

A result has moved when the score changed by more than `[lab.verify] tolerance`, can no longer be scored, or a rerun test flipped between pass and fail. Changed data alone is reported, not judged: a restated revenue figure does not move a price-only strategy. The CLI exits 1 when a result moved.

Every check is kept in `lab_verify_checks` (state migration 149). The latest check of a run decides its `stale` flag in the ledger: the score moved, or the data or the universe under it changed. The console shows "Stale since the check on <date>" on the run and in Lab history, and every run says when it read its data (REQ-LAB-STATE-3, REQ-UX-RESIL-7). A newer check that finds the result again clears the label.

In the console, Lab, More tools, Check again (`/lab/verify`) starts a check for a run id, a strategy id, or every strategy of `[lab.verify] statuses`, and lists recent checks. A run's page and a strategy's Where it came from link to it as Check it again (REQ-LAB-REPRO-7). REST: `GET /api/lab/verify/checks?target=`.

### Kept snapshots (REQ-LAB-REPRO-9, owner LAB5)

When a strategy turns active, a `lab_strategy_snapshot` job copies the lake into a read-only snapshot kept for that strategy. Promotion never waits on the copy, and the weekly `lab_verify` job takes any that are missing. `stonks lab verify --snapshot <strategy>` (or `on_snapshot` in `POST /api/lab/verify`) then rescores on that copy, so a vendor restatement in the live lake cannot move it.

- One snapshot per strategy, under `strategy_snapshots` next to the lake (`[lab.verify] snapshot_dir`). Parquet bars are hard links and count once.
- They use at most `[lab.verify] snapshot_max_gb` (50). Over it, snapshots of retired and unregistered strategies go oldest first. Active and shadow strategies keep theirs, and no new one is taken while there is no room.
- A rescore on a snapshot is not kept as a check, so it never sets or clears the stale label.
- The copy is taken at promotion, not at the lab run. Data restated between the two still shows as changed.

### The manifest (BL-06, P46)

Every lab run stores a manifest in `lab_runs.manifest_json` and in the artifact's `meta.json`. It holds what it takes to rerun the result:

| Part | What it records |
| --- | --- |
| `git_sha`, `git_dirty` | The checkout's commit. An image without `.git` reads `STONKS_GIT_SHA`, which the Dockerfile takes as a build arg and `release.yml` sets. |
| `source_hash` | sha256 over every `.py` file of the `stonks` package (`stonks/code_identity.py`), line endings normalised, computed once per process. |
| `libraries` | Versions of numpy, pandas, scipy, duckdb, scikit-learn, pydantic, optuna, cvxpy, statsmodels, arch, exchange-calendars and QuantLib, plus `uv.lock`, the lock file's sha256 in a checkout. |
| `lake_restore` | The backup the lake was last restored from, with its time and the restore time. Null for a lake never restored. |
| `config_hash` | sha256 of the resolved settings, secrets left out. |
| `data_fingerprint` | Per ticker, every bar from the first stored one to the window end, corporate actions and statement versions. Plus one hash per table in the strategy's `data_tables`. |
| `data_sources` | The sources recorded for each ticker's bars, the tickers nobody recorded one for, and every source that has put data into the lake, by kind of ingest (`lab/data_sources.py`). |
| `quarantined_bars` | How many bars of the run's interval ingest rejected inside the window, in all and per ticker. A bar an admin released is not counted. |
| `universe_membership` | For a run on a stored universe: the membership spans that touch the window, with one sha256 over them. |
| `costs`, `lots`, `shorting`, `backtest` | What every backtest used: costs, lots, shorting, and the fill model, construction, benchmark and embargo. |
| `seeds` | The tuner's seed and every seeded survival test's, from a seed attribute or the `seed` of its options or config. |
| `recipe` | The suite with each test's options, the tuner with its class, seed and options, the objective, the budget, the heatmap and the pinned params. |

A strategy that reads a lake table beyond bars, corporate actions and statements names it in `data_tables` (for example `macro_indicators`, `defi_tvl`, `earnings_calendar`, `corporate_filings`). Each table is hashed up to the window end, only the run's tickers for a per-ticker table. Where a `*_versions` table with `known_at` exists, its rows are hashed too, so a vendor revision changes the hash (P12). A wrapper such as `MacroRegimeFilter` adds the tables of its inner strategy, read from `inner_class_path`. Bookkeeping columns such as `updated_at` are left out, so a re-fetch of the same values changes nothing.

An older fingerprint made with the 550-day warm-up is recomputed with that warm-up, so old runs do not all report changed data.

The factor panel cache puts the source hash in every slot, so a code change misses the cache and never serves a panel the old code computed.

The weekly `lab_verify` job (Sunday 07:00 UTC, all three scheduler backends) reruns every strategy of `[lab.verify] statuses` and sends one operator alert naming the ones that moved. REST: `POST /api/lab/verify` then `GET /api/lab/verify/jobs/{job_id}/result`. MCP: `verify_lab_results`.

```toml
[lab.verify]
tolerance = 0.05        # in the objective's units
statuses = ["active"]   # what the weekly job re-checks
```

### Purged CV, CPCV and labels (BL-45)

- `lab/cv.py` holds `PurgedKFold` and `CombinatorialPurgedKFold`. Both drop train samples whose labels overlap a test block (purge) and the samples right after it (embargo).
- With 6 groups and 2 test groups, CPCV makes 15 splits that chain into 5 full backtest paths.
- The `cpcv` test lays the groups over the whole dataset window. Each split is re-tuned (when the lab run bound a tuner) and fitted on its purged training segments, then backtested on its test groups. It passes when at least 60% of the path Sharpes are positive and the pooled PSR is at least 0.9. Every held-out day is in every path, so the pooled PSR is taken on the bar-by-bar mean of the paths, and each day counts once.
- A split's dataset carries its segments as `LabDataset.train_segments`. `train_windows` lists them. A strategy that reads only `train_window` gets the longest segment, so it never trains on a test block.
- `features/labels.py`: triple-barrier labels (EWMA volatility widths, high and low touches), label concurrency, average uniqueness and the sequential bootstrap.
- `features/ml.py`: `bet_size(p)` turns a probability into a size in 0.1 steps (0 at p = 0.5), `break_even_probability(tp, sl)` is `sl / (tp + sl)`, and `Classifier.fit` takes `sample_weight`.

### Crisis and stress (BL-48)

- `crisis` checks the GFC, the 2011 euro crisis, Q4 2018, COVID, 2022 H1 and the 2022 crypto collapse. Windows with no data are skipped and `crisis_coverage` reports the share covered. With no window covered the test passes with a note (P35 says "where data allows"). Set `require_coverage` to fail instead.
- `stress` simulates the validation window 200 times, by a stationary block bootstrap of whole bars (mean block 20) or by GARCH-t filtered historical simulation (`method="garch_fhs"`). Every ticker draws the same days, so correlations survive. It is not in a preset: it is slow, so ask for it with `--tests stress`.
- `features/vol_forecast.py` is the `VolForecaster` seam: `ewma`, `garch` (GARCH(1,1)-t, the `arch` library wrapped, only plain floats leave the fit) and `har_rv`.

## Run sequence

```mermaid
sequenceDiagram
    participant User
    participant Runner as lab.runner
    participant Ledger as TrialLedger
    participant Tuner
    participant BT as Backtester
    participant Suite as SurvivalSuite
    participant Reg as StrategyRegistry
    User->>Runner: stonks lab run <id>
    Runner->>Runner: preflight (coverage, flags, membership)
    Runner->>Ledger: pre-register (hypothesis, premortem, manifest)
    Runner->>Tuner: tune on the train window
    loop each trial (parallel)
        Tuner->>BT: backtest(params)
        BT-->>Tuner: score and per-bar returns
    end
    Tuner-->>Runner: best params
    Runner->>Ledger: record trials
    Runner->>Runner: fit(best params)
    Runner->>Suite: run tests on the embargoed dataset
    Suite-->>Runner: reports
    Runner->>Ledger: verdict
    opt --register and every test passed
        Runner->>Reg: register in shadow
    end
```

```bash
uv run stonks lab run momentum --tickers AAPL.US,MSFT.US --start 2023-01-01 --end 2025-01-01 \
  --preset promotion --hypothesis "winners keep winning for months" --register
uv run stonks lab sweep --start 2023-01-01 --end 2025-01-01 --csv-out sweep.csv
```

`lab sweep` runs every catalogued strategy (or `--strategies`) over one basket and summarises the verdicts. It ranks the rows by the deflated Sharpe of each run's validation returns across the sweep (`adjusted_score`, `rank`): the chance the result beats the best Sharpe that as many skill-less strategies would show. The raw rank by tuning score (`raw_rank`) is shown beside it (REQ-LAB-SWEEP-4, P3).

### Preflight and universes

Before tuning, the runner checks the data (`lab/preflight.py`). An empty universe, or no bars at all in the window, stops the run with a clear message. Everything else is a warning: missing tickers, data that starts late, too little history for the strategy's `required_history_bars`, quarantined bars, audit flags, a static ticker list (survivorship bias, P14), members of the named universe missing from the dataset, a long window with no delisted name, zero costs, a benchmark with no bars, a benchmark in another currency with no rates (`benchmark_no_fx_rates`), a reference ticker the strategy reads with no bars (`missing_reference_data`), tickers that are never members of the named universe in the window (`not_members`, they never trade), and tickers whose prices could not be fetched first (`ensure_incomplete`, also with the preflight off). Three checks on what the basket trades always stop the run (REQ-LAB-DATA-15, REQ-LAB-DATA-16): a basket in more than one currency whose exchange rates do not cover the window (`missing_fx_rates`, it names the pair to load with `stonks ingest fx`), a basket of an asset class the strategy does not declare in `applicable_asset_classes` (`asset_class_not_applicable`, it names the class), and a mix of classes the strategy does not all declare (`mixed_asset_classes`). A run also warns with `reused_window` when its strategy class was already scored `[lab] window_reuse_limit` times (default 10) on the same validation window, which has then become in-sample (REQ-LAB-DATA-13, P7). It warns with `many_free_params` when the strategy tunes more settings than `[lab] free_params_limit` (default 5, pinned settings not counted), because each extra one makes overfitting easier (REQ-LAB-TUNE-9, P4). That one stays a warning with the strict preflight, since it is about the strategy and not the data. Warnings go to the log and to the run manifest. `LabRunner(strict_preflight=True)` turns them into errors, and `preflight=False` turns the check off. A preflight that crashes never blocks a run.

`lab/universe.py` resolves a universe on a date. It takes a universe id (rows in `universe_membership`), a static list, or a rule with `min_adv`, `asset_classes` and `exclude_sectors`. A rule includes a delisted name up to its delisting date. `resolve_window` gives every name that was in the universe at any point in a window.

## Backtester

- Interval-aware: `BacktestConfig.interval` is any `Interval`; `rebalance_every_bars` counts bars.
- One account currency, in its major unit (`BacktestConfig.account_currency`, `fx/account.py`): pence are read as pounds, and shares in other currencies are converted at the rate known on each day ([details](../design/whole-shares-and-fees.md#changing-currency-in-a-test)).
- Orders decided on bar t fill at the next bar's open. Equity is marked at each close, carried forward for tickers with no bar.
- With a `universe_id` (`BacktestConfig.universe_id`, passed through from the lab dataset) a name is traded only on days it is a member of that universe. Buys of other names are dropped and a holding that leaves is sold (P14).
- `SimulatedBroker` uses the same `Broker` protocol as production. Its `FillModel` caps participation, fills limit and stop orders from the bar range and guards gaps. The gap limit is never shorter than two bars, so weekly and monthly runs fill. Its `CostModel` charges per-asset-class spread, fees and impact (`[backtest.costs]`, realistic by default). I-Star annualises volatility with the bars per year of the interval on each asset class's calendar. Lagged ADV and volatility are split-adjusted.
- Splits and cash dividends are applied on their ex-dates.
- When a construction method is configured, the engine runs the same construction pipeline as the tick (`portfolio/pipeline.py`). Its daily history is rebased to the raw close of each decision's last bar, so a split after the decision never changes risk sizing. Risk rules see each position's entry date, and a rule's date-keyed client id gets the bar time added.
- `BacktestReport` carries the trade ledger, Sharpe, Sortino, Calmar, drawdown and its duration, Ulcer index, VaR, ES, skew, kurtosis, turnover and costs, plus benchmark alpha and beta. The ledger pools lots per ticker: a sell closes its own strategy's lots first, then any other lot, so an owner change or a risk-rule exit never leaves a lot open.
- Intraday Sharpe counts whole bars per session: a 6.5 hour session has 7 hourly bars and 2 four-hour bars.
- `equal_weight_top_n` and `inverse_vol` rank their signals, so every positive pick can be held. In `vol_target` a name at forecast 0 keeps its instrument weight slice (Carver).

## Signal research

`lab/signal_eval.py` treats `estimate_return` as a signal and measures its rank IC against forward returns over several horizons. `--events` adds the event study.

```bash
uv run python -m stonks.lab.signal_eval --strategy momentum --tickers AAPL.US,MSFT.US --events --html signal.html
```
