# Stonks research lab: requirements

Date: 2026-12-06. Baseline: branch feat/roadmap (the working tree moved during the read, so line numbers are as of this pass). Area: the research lab (runs, tuning, objectives, survival tests, verdicts, the trial ledger, verify, signal IC, sweeps, live progress), across `src/stonks/lab`, `src/stonks/stats`, `src/stonks/backtest`, `app/lab.py`, the `/api/lab/*` routes, the Lab console pages, the CLI and the MCP tools. Factors, options backtests and the Studio rule builder have their own files. Here they appear only where they run through the lab.

## How to read this

- Owner correction (2026-12-06): Stonks has open sign-up. Anyone who reaches the platform can register an account, and an admin can still create accounts. Rows here follow that. Rows marked "Intent review" come from the open sign-up and cross-area review of the same day. Sign-up itself is specified in [acct.md](acct.md) section 15 (REG).
- ID: `REQ-LAB-<SUB>-<n>`. Numbers are stable. Add new items at the end of a section.
- Priority: must (v1 ships without it only by an owner decision), should (v1 target), could (later or if cheap).
- Status: existing (the code does it today, evidence cited), partial (what is missing is said), new (not built).
- Evidence or source: file:line or test for existing and partial items. Principle P-numbers are from `docs/principles.md`. A URL marks researched practice.
- Bar for every item: never crash, never stall, no look-ahead (P12), every trial counted (P2), vendor-neutral names, phone first, roles viewer, trader and admin, research never mistaken for paper or live money.
- Note: never crash, never stall is principle P49 in `docs/principles.md` (PR #101). Owner decisions of 2026-12-06 are in [decisions.md](decisions.md).

## 1. Run orchestration (RUN)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-RUN-1 | A lab run goes through the steps preflight, pre-register, tune, fit, survival suite and verdict in that order, and each run gets its own `run_id`. | must | existing | `lab/runner.py:1-30`, `lab/runner.py:248-338` |
| REQ-LAB-RUN-2 | The verdict is "pass" only when the suite has at least one test and every test passed. An empty suite is never a pass. | must | existing | `lab/runner.py:516`, `tests/unit/test_lab_runner_ledger.py:336` |
| REQ-LAB-RUN-3 | A run that registers (`register_strategy` or `register_if_passes`) defaults to the `promotion` suite, and any other run defaults to `quick`. | must | existing | `app/lab.py` `LabRunOptions.suite`, P10 |
| REQ-LAB-RUN-4 | With `register_if_passes`, a run whose verdict is not "pass" registers nothing, and neither does the Studio's register hook. | must | existing | `app/lab.py:936`, `tests/integration/app/test_lab_run_options.py:52,74` |
| REQ-LAB-RUN-5 | A request that sets both `register_strategy` and `register_if_passes`, or gives options for a test that is not in the suite, is refused with a 422 before any job starts. | must | existing | `app/lab.py:593` `_check_options`, `tests/unit/test_app_lab_requests.py` |
| REQ-LAB-RUN-6 | A bad tuner option or an unknown heatmap axis fails the request before any work starts, not as a failed job. | must | existing | `app/lab.py` `_check_tuner_options`, `lab/runner.py:265` `pick_axes`, `tests/unit/test_lab_heatmap.py:45` |
| REQ-LAB-RUN-7 | A run that crashes is closed in the ledger with verdict `error`, a plain message for everyone and the raw error with configured secrets removed for admins. | must | existing | `lab/runner.py:92-100,340-352`, `tests/unit/test_lab_runner_ledger.py:192,199,208` |
| REQ-LAB-RUN-8 | A search where every trial failed ends with verdict `error` and the message "Every trial of the search failed", never with a best score of 0.0. | must | existing | `lab/runner.py:98`, `tests/unit/test_lab_tuning_failed.py:28,35` |
| REQ-LAB-RUN-9 | A survival test that raises is reported as a failed test with an "error" note while the other tests still run and report, so one broken test never loses the whole suite. | should | new | `lab/survival/base.py:93-114` lets the exception end the run. Never-crash rule. |
| REQ-LAB-RUN-10 | Each run's suite gets a fresh copy of the dataset embargoed for the fitted strategy, so nothing leaks between runs or from tuning into the suite. | must | existing | `lab/runner.py:137` `suite_dataset`, `tests/unit/test_lab_runner_ledger.py:303,312` |
| REQ-LAB-RUN-11 | A run that names a stored universe with `ensure_data` first runs a chained `lab_ensure` job under the `lake_write` lock, and a failed fetch fails the run with a plain reason. | must | existing | `app/lab.py:1211`, `app/lab.py` `_ensure_first` |
| REQ-LAB-RUN-12 | A registering run and every sweep must carry a hypothesis of at least 20 characters and a premortem, or it is refused with a 422 that says why. Other non-registering runs may leave both empty. | must | existing | `src/stonks/lab/governance.py` `hypothesis_problem`, `app/lab.py` `_hypothesis_before_registering`, `app/sweep.py` `SweepRequest._valid`, `tests/unit/test_lab_governance.py`; Owner LAB4 (2026-12-06) |
| REQ-LAB-RUN-13 | A lab run has no hard wall-time limit. When a run's progress tree has not moved for 30 minutes, the run is marked stalled on the Lab and Jobs pages and one alert goes to its owner and the admins, naming the last stage that moved. | should | existing | The stalled mark: `Job.stalled_since` and `stalled_step` from `stalled_lab_job_minutes` (`src/stonks/app/jobs.py` `_row_to_job`), shown with Cancel and "Cancel and run again" (`web/src/app/shared/ui/live-progress.ts`, `web/src/app/pages/ops/jobs.page.ts`), `tests/unit/test_lab_run_stall.py`; the health page lists it (`app/degraded.py` `_lab_jobs`). The alert: `src/stonks/app/lab_stalls.py`, scheduler job `lab_stalls` (`scheduling/config.py`), `tests/unit/test_lab_fairness_and_alerts.py`; Owner LAB1 (2026-12-06) |
| REQ-LAB-RUN-14 | A run's window must have `start` before `end`, both inside the lake's priced range, and an `end` in the future is refused with a 422 in words. | must | partial | `app/lab.py:249-250` checks start before end. No check found for a future end or a window outside the lake; the preflight catches missing bars only after the job starts. |
| REQ-LAB-RUN-15 | When the server restarts, every lab job left queued or running is marked failed with "the server stopped before the job finished", and its ledger run is closed by the reaper with its budget counted. | must | existing | `app/jobs.py:366-377` `recover_interrupted`, `lab/runner.py:359-370` reaper |
| REQ-LAB-RUN-16 | A run that passes but whose registry write fails ends as `error` with a plain reason, registers nothing half-way, and keeps its ledger record and verdict. | must | new | No test found for a failing register step after a pass in `tests/integration/app/test_lab_run_options.py`. Never-crash rule. |
| REQ-LAB-RUN-17 | A lab run that is waiting for the `lake_write` lane (a running backfill or ensure) shows "Waiting for the data writer" as its stage, not a frozen bar. | should | new | `app/jobs.py:16-25,718` lanes. No waiting label found. Interaction with the data area. |
| REQ-LAB-RUN-18 | Every lab backtest (tuning, fit and each robustness test) lists only the run's data tickers to its strategy (universe, references, benchmark), the same names a worker snapshot holds, so a strategy with an empty `universe` param never ranks or scans the whole lake. A cancel interrupts the lake query the run is in. | must | existing | `src/stonks/lab/backtesting.py` `backtest_config` (`listed_tickers`), `src/stonks/store/pit.py` `PitSession(listed=...)`, `src/stonks/app/lab.py` `run_lab_class` (`lake.interrupt` on cancel), `tests/unit/test_lab_run_stall.py`. P49, the stuck run of 2026-12-06. |
| REQ-LAB-RUN-19 | An API, MCP or Studio backtest lists only its request's names to the strategy (universe, the strategy's reference tickers, the benchmark), as lab backtests do (REQ-LAB-RUN-18), and a decision's point-in-time view and the memos keyed by it are freed once the backtest moves on, so a backtest's memory follows its universe and not the size of the lake. | must | existing | `src/stonks/app/lab.py` `backtest_report` (`listed_tickers`), `src/stonks/strategies/_common.py` `BarCache.clamped` (keeps the cutoff, not the view), `src/stonks/store/pit.py` `bar_cutoffs`, `tests/integration/test_api_backtest_scope.py`, `tests/unit/test_bar_cache.py::test_decision_views_are_freed_once_the_backtest_drops_them`. P49, the 103 GB incident of 2026-12-08. |

## 2. Tuning and objectives (TUNE)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-TUNE-1 | The tuners `grid`, `random`, `optuna` (samplers tpe, nsga2, random, with optional pruning) and `prescreen` are found from the tuner registry, and a new tuner is one new module. | must | existing | `lab/tuning/registry.py`, `tests/unit/test_lab_tuner_registry.py`, CLAUDE.md "Registries, not lists" |
| REQ-LAB-TUNE-2 | The objectives `sharpe`, `cagr`, `final_return`, `sortino`, `calmar`, `sharpe_dd`, `multi` and the purged-fold `cv_sharpe`, `cv_cagr` and `cv_final_return` are found from the objective registry, plugins included. | must | existing | `lab/objectives.py:54-325`, `tests/unit/test_lab_objective_registry.py` |
| REQ-LAB-TUNE-3 | `GET /api/lab/tuners` and `GET /api/lab/objectives` list every tuner and objective with a plain label, a description and the JSON Schema of its options. | must | existing | `api/routers/lab.py` `listLabTuners`, `listLabObjectives` |
| REQ-LAB-TUNE-4 | The tuning budget is between 1 and 1000 trials per run. | must | existing | `app/lab.py:465` |
| REQ-LAB-TUNE-5 | Tuning with the same seed, data and settings gives the same trials and winner for any number of workers. | must | existing | `tests/integration/app/test_lab_wiring.py:120`, P45, P46 |
| REQ-LAB-TUNE-6 | Every parameter set the prescreen tuner screens out is recorded as a trial. | must | existing | P2 text, `lab/vectorized.py`, `tests/unit/test_lab_vectorized.py:110` |
| REQ-LAB-TUNE-7 | A heatmap sweep scores a 2D grid of two parameters around the tuned set, adds every cell to the run's trials and leaves the tuner's winner unchanged. | should | existing | `lab/runner.py:500-538`, `tests/unit/test_lab_trial_sink.py:148` |
| REQ-LAB-TUNE-8 | Fixed params (`--params`, a class ref's pinned params) stay pinned in tuning and in every re-tuning survival test, and a param the class does not declare is refused. | must | existing | `tests/integration/app/test_lab_run_options.py:162,181` |
| REQ-LAB-TUNE-9 | A lab run warns, on the result and in the form, when the strategy tunes more than a set number of free parameters (default 5), because each extra parameter raises the risk of overfitting. | could | new | P4. [QuantConnect research guide](https://www.quantconnect.com/docs/v2/cloud-platform/backtesting/research-guide) |
| REQ-LAB-TUNE-10 | The grid tuner refuses a grid whose cell count is larger than the budget, or warns and samples it, and says which it did. | should | new | `app/lab.py:465,476` bound budget (1-1000) and grid size (1-50) separately. No check of their product found. |

## 3. Survival tests and verdicts (SURV)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-SURV-1 | Survival tests are found from the registry, and the presets `quick` (oos, period_stability), `standard` and `promotion` name their tests in one place. | must | existing | `lab/survival/registry.py:64-94`, `tests/unit/test_survival_registry.py` |
| REQ-LAB-SURV-2 | The `promotion` preset runs oos, walk_forward, deflated_sharpe, pbo, mc_trades, cost_stress, plateau, cross_instrument, benchmark_relative, mcpt (200 permutations), event_study, vs_random, cpcv, crisis and data_snooping. | must | existing | `lab/survival/registry.py:75-113` |
| REQ-LAB-SURV-3 | The `oos` test passes only when the PSR of the validation window, using the measured skew, kurtosis and lag-1 autocorrelation, is at least 0.95 and at least 20 trades closed. | must | existing | `lab/survival/oos.py:5-14,85`, `tests/unit/test_survival_oos_gate.py:50,58`, P8, [Bailey and López de Prado, Sharpe ratio efficient frontier](https://papers.ssrn.com/abstract=1821643) |
| REQ-LAB-SURV-4 | The `deflated_sharpe` test passes only at DSR >= 0.95, and it deflates by the largest of the class, family and searched trial counts. | must | existing | `lab/survival/deflated_sharpe.py:71,142,152`, `tests/unit/test_survival_deflated_sharpe.py:83`, `tests/unit/test_trial_family.py:56`, P3, [Deflated Sharpe ratio](https://papers.ssrn.com/abstract=2460551) |
| REQ-LAB-SURV-5 | The `pbo` test estimates the probability of backtest overfitting by CSCV and passes at PBO <= 0.2, and with too few usable trials it fails for lack of data. | must | existing | `lab/survival/pbo.py:7-15,69,126`, `tests/unit/test_survival_pbo.py:47,54`, [Bailey et al., PBO](https://papers.ssrn.com/abstract=2326253) |
| REQ-LAB-SURV-6 | The `cpcv` test runs combinatorial purged cross-validation (6 groups, 2 test groups in promotion) and passes when at least 60% of path Sharpes are above zero and the pooled PSR is at least 0.9. | must | existing | `lab/survival/cpcv.py:28-29`, `tests/unit/test_survival_cpcv.py:64,86`, López de Prado, AFML ch. 12 |
| REQ-LAB-SURV-7 | The `walk_forward` test needs a walk-forward efficiency of at least 0.5, and a run with no finite fold score fails. | must | existing | `lab/survival/walk_forward.py:60-65`, P10, `tests/unit/test_walk_forward_folds.py` |
| REQ-LAB-SURV-8 | The `cost_stress` test fails a strategy whose Sharpe at 2x modelled costs falls below the set share of its 1x Sharpe, or whose costs eat more than a third of its pre-cost Sharpe. | must | existing | `lab/survival/cost_stress.py:12-25`, P19, `tests/integration/test_cost_stress_survival.py` |
| REQ-LAB-SURV-9 | The `mcpt` permutation test passes when at most 5% of shuffled histories do as well as the real one, and it re-tunes per permutation when the fit is non-trivial. | must | existing | `lab/survival/permutation.py:245-275`, `lab/survival/registry.py:103`, P6 |
| REQ-LAB-SURV-10 | The `data_snooping` test runs White's Reality Check, Hansen's SPA and Romano-Wolf over the trial family, and fails on noise. | must | existing | `lab/survival/data_snooping.py:8-56`, `tests/unit/test_survival_data_snooping.py:58,65` |
| REQ-LAB-SURV-11 | Each survival report keeps its id, passed flag, metrics and a plain note, and the result says "survived" or "did not survive" in the product's words. | must | existing | `app/lab.py` `LabRunView.robustness`, `web/src/app/shared/lab-results/lab-run-result.ts:31-51` |
| REQ-LAB-SURV-12 | `GET /api/lab/survival-tests` lists every test with the JSON Schema of its options and the presets that run it, and `GET /api/lab/survival-presets` lists the presets. | must | existing | `api/routers/lab.py:124`, `listSurvivalPresets` |
| REQ-LAB-SURV-13 | A test that cannot judge for lack of data (too few trades, bars or trials) fails with a note that names the missing data, and never passes. | must | existing | `lab/survival/pbo.py:12`, `lab/survival/benchmark_relative.py:16`, `tests/unit/test_survival_data_snooping.py:78` |
| REQ-LAB-SURV-14 | The go-live gate refuses promotion unless the strategy has a stored report for every test of the `promotion` preset. | must | existing | `production/golive.py:42,116,336`, P10 |
| REQ-LAB-SURV-15 | Each result shows a haircut Sharpe (the Sharpe after a multiple-testing adjustment for the trial count) next to the raw Sharpe. | could | new | P3. [Harvey and Liu, Backtesting](https://papers.ssrn.com/abstract=2345489) |
| REQ-LAB-SURV-16 | Each survival test's pass threshold and options in the result are the ones it actually used, so a reader can see a lowered threshold (for example a custom `max_p_value`). | must | partial | Options are passed per test (`app/lab.py:302-303`, `test_options`). Not verified that every report's `metrics` echo the threshold used. |
| REQ-LAB-SURV-17 | A promotion-preset report older than the strategy's current version, or run on a different universe or interval than the subscription trades, does not satisfy the go-live gate. | should | new | `production/golive.py:42,116,336` checks that reports exist, not that they match the strategy version and dataset. Interaction with the registry area. |

## 4. Data, point in time and costs (DATA)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-DATA-1 | Before tuning, the preflight checks coverage, history, warm-up, quarantined bars, statement flags, universe membership, reused tickers, delisted names, benchmark and costs, and an error stops the run with a plain reason. | must | existing | `lab/preflight.py:129-442` (codes `empty_universe` to `zero_costs`), `tests/unit/test_lab_preflight.py:69,77`, `tests/unit/test_lab_runner_preflight.py` |
| REQ-LAB-DATA-2 | `--strict` turns every preflight warning into an error, `--no-preflight` skips it, and warnings ride on the result and in the manifest. | must | existing | `config.py:617-622`, `lab/runner.py:565-595` |
| REQ-LAB-DATA-3 | A preflight that crashes logs a warning and the run goes on, so the check never blocks a run by itself. | must | existing | `lab/runner.py:572-582` |
| REQ-LAB-DATA-4 | A forecaster whose pretraining cutoff falls after the validation start is refused before any data is fetched, even with the preflight off. | must | existing | `lab/runner.py:267-272` `forecast_cutoff_issues`, roadmap 23.11 |
| REQ-LAB-DATA-5 | Every strategy in a lab backtest reads the lake only through `PointInTimeLake` clamped to the decision bar, and fills happen at the next bar's open. | must | existing | P12, `backtest/engine.py:14,448`, `tests/unit/test_pit_catalog.py:250,257`, `tests/integration/test_backtester_pit.py` |
| REQ-LAB-DATA-6 | Train and validation windows are separated by an embargo of at least the strategy's label horizon, and a window that leaves no validation data is refused. | must | existing | P9, `config.py:612`, `app/lab.py:517,649`, `tests/unit/test_lab_dataset_embargo.py:28,41` |
| REQ-LAB-DATA-7 | A run over a stored universe trades a name only on days it is a member, and a delisted holding settles at its last close. | must | existing | P14, `tests/integration/test_backtester_membership.py`, `tests/integration/test_backtester_delisting.py` |
| REQ-LAB-DATA-8 | Lab runs use the configured realistic cost model by default, and a zero-cost run logs a warning and shows the `zero_costs` preflight warning. | must | existing | P18, `lab/runner.py:302-311`, `tests/integration/app/test_lab_wiring.py:137,147` |
| REQ-LAB-DATA-9 | Every lab run and backtest compares the strategy with a benchmark (`auto`: SPY.US when priced, else the equal-weight universe) over the validation window. | must | existing | P15, `config.py:606-609`, `tests/integration/test_lab_backtesting_benchmark.py` |
| REQ-LAB-DATA-10 | An intraday run splits train and validation by whole sessions with an embargo of at least one session. | must | existing | P9, `tests/unit/test_lab_dataset_sessions.py`, `tests/integration/test_lab_intraday.py` |
| REQ-LAB-DATA-11 | Lab results, the ledger and the manifest use domain names only (ticker, interval, window, costs), never vendor field names. | must | existing | `lab/manifest.py:1-31`, `app/lab.py` `LabRunView`, CLAUDE.md "Vendor-agnostic schemas" |
| REQ-LAB-DATA-12 | Each strategy class has a final holdout window (the lockbox), by default the last 12 months before today, that tuning and ordinary runs never read. Only an admin can open it, with a reason, and the ledger records each opening, by whom and why. | should | existing | `src/stonks/app/lab_lockbox.py`, state migration `083_lab_governance.sql` (`lab_lockbox_openings`), `GET /api/lab/lockbox`, `tests/integration/app/multiuser/test_lab_governance_api.py`. P7; Owner LAB2 (2026-12-06) |
| REQ-LAB-DATA-13 | A run warns when the same strategy class has already been scored on the same validation window more than a set number of times (default 10), because the window has become in-sample. | should | new | P7, [QuantConnect parameters](https://www.quantconnect.com/docs/v2/writing-algorithms/optimization/parameters) |
| REQ-LAB-DATA-14 | Prices used in a lab backtest are split- and dividend-adjusted the same way the tick uses them, and the manifest records which adjustment was used. | must | partial | P12 covers timing. Adjustment basis is not named in `lab/manifest.py:1-31`. |
| REQ-LAB-DATA-15 | A run whose basket mixes trading currencies or asset classes either converts to one base currency through `fx/` or is refused by the preflight with a plain reason. | should | new | Preflight codes (`lab/preflight.py`) have no currency or asset-class check. Interaction with the fx and universes areas. |
| REQ-LAB-DATA-16 | A strategy that does not declare the basket's asset class (`applicable_asset_classes`) is refused before tuning with the class named. | should | new | CLAUDE.md "Strategies declare `applicable_asset_classes`". No preflight code for it found. |
| REQ-LAB-DATA-17 | Every console form that starts a lab run, sweep or factor test starts on a window that ends the day before the server's lockbox. A window that reaches into it is said next to the window before anything is sent, with a one-click fix to end the day before. Admins alone see an optional reason that opens the lockbox. A lockbox refusal that still comes back is shown by the window, not as a generic error. | must | existing | `web/src/app/pages/lab/lockbox.ts`, `web/src/app/pages/lab/lockbox-state.service.ts`, `web/src/app/pages/lab/lockbox-note.ts`, `web/src/app/pages/lab/lockbox-note.spec.ts`, `web/src/app/pages/studio/draft-test.spec.ts`, `tests/e2e/test_journeys_lockbox.py`, `docs/ui.md`. REQ-LAB-DATA-12 |

## 5. Trial ledger and counting (LEDG)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-LEDG-1 | A run is pre-registered in `lab_runs` with hypothesis, premortem, tuner, objective, budget, seed, dataset and manifest before its first trial. | must | existing | `lab/runner.py:286-301`, `tests/unit/test_lab_runner_ledger.py:136` |
| REQ-LAB-LEDG-2 | Each trial is written to `lab_trials` as soon as it finishes, with params, score, status and seed, so a cancel or a crash cannot hide trials that already ran. | must | existing | P2, `lab/runner.py:626-656`, `tests/unit/test_lab_trial_sink.py:81,129,139` |
| REQ-LAB-LEDG-3 | A run left without a verdict past the lease is closed by the reaper, and its whole budget counts as failed trials. | must | existing | `lab/runner.py:359-370`, `tests/unit/test_lab_run_reaper.py:45,84,111`, `tests/unit/test_trial_family.py:47` |
| REQ-LAB-LEDG-4 | Every run reports the trials it ran, the trials of its class across all runs and, inside a research session, the family's trials. | must | existing | `app/lab.py` `LabRunView.n_trials_*`, `tests/unit/test_lab_runner_ledger.py:167,361` |
| REQ-LAB-LEDG-5 | A trial-count failure in the ledger logs a warning and never stops the run. | must | existing | `lab/runner.py:654-656` |
| REQ-LAB-LEDG-6 | `GET /api/lab/ledger` lists runs newest first with class, hypothesis, tuner, budget, trials and verdict, and `GET /api/lab/ledger/{run_id}` shows every trial and the class count. | must | existing | `api/routers/ledger.py:19-55`, `tests/integration/app/multiuser/test_trial_ledger_api.py:39,60` |
| REQ-LAB-LEDG-7 | A trader can download the trial ledger as CSV (every trial of every run, or one run). | should | existing | `api/routers/exports.py:105-122` (`/api/exports/lab-trials`, needs `lab.run`) |
| REQ-LAB-LEDG-8 | Every Sharpe, score or return shown for a lab result (lab result, ledger, sweep row, tear sheet, leaderboard) is shown with its trial count beside it. | must | partial | Lab result and ledger show it (`web/src/app/shared/lab-results/lab-run-result.ts:137,143`, `web/src/app/pages/lab/ledger-run.page.ts:128,137`). Sweep rows show only `n_trials` for the run, not the class count (`app/sweep.py:316-328`). P2. |
| REQ-LAB-LEDG-9 | `lab_runs` and `lab_trials` rows are never deleted or edited after the verdict, by any role or job, and a database trigger refuses it. | must | partial | Only `TrialLedger` writes them (`store/migrations_sqlite/008_lab_trials.sql:4`), but there is no trigger and `lab_trials` cascades on delete. P2. Append-only rule in CLAUDE.md does not list them. |
| REQ-LAB-LEDG-10 | Each ledger run records who or what started it (user, CLI, scheduler, assistant session or lab worker). | should | new | `lab_runs` has no actor column; only API runs link to a job through `job_id` (`064_job_progress.sql:11`). CLI and scheduled runs have no actor. |
| REQ-LAB-LEDG-11 | Per-trial return files under `data/artifacts/_trials/` are kept as long as their ledger run, a missing file makes PBO and data snooping fail for lack of data rather than crash, and `stonks backup` includes them. | should | partial | `008_lab_trials.sql:5` (location). Not verified that `ops/` backs them up or that a missing file is handled. |

## 6. Reproducibility and verify (REPRO)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-REPRO-1 | Each run stores a manifest with git sha and dirty flag, source hash, library versions and `uv.lock` hash, a config hash without secrets, a data fingerprint, costs, backtest settings, dataset, seeds and the search recipe. | must | existing | P46, `lab/manifest.py:1-31`, `tests/unit/test_lab_manifest.py:31,37,48` |
| REQ-LAB-REPRO-2 | A manifest that fails to build logs a warning and the run goes on. | must | existing | `lab/runner.py:613-622` |
| REQ-LAB-REPRO-3 | `stonks lab verify` reruns the tuner's chosen trial from the stored manifest with the trial's seed, reports the stored and new score, and marks the result moved when the gap is above `[lab.verify] tolerance` (default 0.05). | must | existing | `lab/verify.py:1-24,199-251`, `lab/verify_settings.py`, `tests/integration/test_lab_verify_rescore.py:69,114` |
| REQ-LAB-REPRO-4 | Verify lists the tickers whose bars, corporate actions or statement versions changed since the run, with restated statements named apart, and does not judge a changed fingerprint alone. | must | existing | `lab/verify.py:7-23`, `tests/unit/test_lab_verify.py:36` |
| REQ-LAB-REPRO-5 | A weekly `lab_verify` job reruns every active strategy and raises one operator alert for the ones that moved. | must | existing | `scheduling/config.py:221`, `scheduling/api_backend.py:399`, `tests/unit/test_lab_verify.py:46`, `tests/integration/app/test_scheduling_lab_verify.py` |
| REQ-LAB-REPRO-6 | Verify is reachable from the API, the CLI and MCP (`verify_lab_results`). | must | existing | `api/routers/lab_verify.py`, `cli.py` `lab verify`, `mcp/tools/jobs.py:441` |
| REQ-LAB-REPRO-7 | A trader can start verify for a run or a strategy from the console and read the stored score, the rerun score, the moved flag and the changed tickers there. | should | new | The console has the generated client only (`web/src/app/api/generated/sdk.gen.ts`), no page calls it. The e2e test uses the raw API (`tests/e2e/test_journeys_build_and_research.py:234`). |
| REQ-LAB-REPRO-8 | Verify can rerun the whole survival suite from the manifest and report any test whose pass or fail changed. | could | new | `lab/verify.py:1-24` rescores one trial only. P46. |
| REQ-LAB-REPRO-9 | The read-only lake snapshot of every promoted strategy's lab run is kept, so verify can rerun on the exact data after vendor restatements. Snapshots use at most 50 GB (a setting); when full, snapshots of retired strategies are pruned oldest first and an active strategy's snapshot is always kept. | should | new | Snapshots exist for offload (`lab/offload/snapshot.py`). [Zipline data bundles](https://zipline.ml4trading.io/bundles.html), [MLflow tracking](https://mlflow.org/docs/latest/tracking.html); Owner LAB5 (2026-12-06) |
| REQ-LAB-REPRO-10 | Verify on a run whose manifest is from a different code version says so first ("Code changed since this run: <sha> to <sha>") and still reruns. | should | partial | The manifest stores git sha and source hash (`lab/manifest.py`). Not verified that verify reports a code change apart from a data change. |

## 7. Signal research (SIG)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-SIG-1 | The signal IC job reports rank IC, ICIR, decay, quantile spread and turnover of a strategy's scores, with forward returns starting at the next open and never past the window end. | must | existing | P5, `lab/signal_eval.py`, `tests/unit/test_signal_eval.py:47,59,73,87` |
| REQ-LAB-SIG-2 | IC standard errors are HAC (Newey-West) and handle gaps in the date series. | must | existing | `lab/signal_eval.py:369-400`, `stats/hac.py` |
| REQ-LAB-SIG-3 | A date with fewer than `min_names` scored names (default 5) has no IC. | must | existing | `app/signals.py:40` |
| REQ-LAB-SIG-4 | Signal IC runs from the CLI (`stonks lab ic`), the API (`POST /api/lab/signal-ic`), MCP (`run_signal_ic`) and the console (`/lab/signal-ic`). | must | existing | `cli.py:1543`, `api/routers/signals.py:19`, `mcp/tools/jobs.py:400`, `web/src/app/pages/lab/lab.routes.ts` |
| REQ-LAB-SIG-5 | The `event_study` and `vs_random` survival tests judge the signal against baseline drift and against random entries. | must | existing | P5, P6, `lab/survival/event_study.py`, `lab/survival/vs_random.py` |
| REQ-LAB-SIG-6 | Signal IC runs count as trials in the ledger of their strategy class, because looking at IC and then tuning is a search too. | should | existing | `src/stonks/lab/research_trials.py` `record_signal_ic`, `app/signals.py`, `tests/integration/app/test_api_signals.py`. P2; Owner LAB6: yes (2026-12-06) |

## 8. Sweeps (SWEEP)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-SWEEP-1 | A sweep runs every catalogued strategy, or the ones named, through the lab on one basket, never registers and writes every run to the ledger. | must | existing | `api/routers/lab.py` `startSweep`, `app/sweep.py:186-240`, `tests/integration/test_lab_sweep.py` |
| REQ-LAB-SWEEP-2 | A strategy that errors in a sweep becomes an `error` row with a plain reason, and the other rows still finish. | must | existing | `app/sweep.py:59-70` (`verdict` "error", `error`) |
| REQ-LAB-SWEEP-3 | Sweep results show passed, failed and error counts and can be saved as CSV or JSON from the CLI. | should | existing | `app/sweep.py:261-275,330-337` |
| REQ-LAB-SWEEP-4 | Sweep results rank strategies by a score adjusted for the number of strategies tried (deflated Sharpe or a Benjamini-Hochberg adjusted p-value), and the raw rank is shown only beside it. | should | new | `app/sweep.py:316-337` has no adjustment, though `stats/multiple_testing.py:25` has BH. P3. [Harvey, Liu and Zhu, cross-section of expected returns](https://papers.ssrn.com/abstract=2249314) |
| REQ-LAB-SWEEP-5 | The sweep form states how many lab runs it will start before it starts, and a basket with no tickers is refused in words. | must | existing | `tests/e2e/test_journeys_build_and_research.py:243-266` |
| REQ-LAB-SWEEP-6 | A sweep is limited to a set number of strategies times tickers (default 50 strategies, 500 tickers) and says the limit when refused. | should | existing | `src/stonks/lab/governance.py` `check_sweep_limits`, `[lab.limits]`, `tests/integration/app/multiuser/test_lab_governance_api.py`; Owner LAB8: 50 strategies per sweep (2026-12-06) |
| REQ-LAB-SWEEP-7 | A cancelled sweep keeps the rows that finished, marks the rest "cancelled", and every started run stays in the ledger. | must | partial | Cancel exists for lab jobs (`app/lab.py:1209`). No sweep cancel test found. |

## 9. Progress, cancel and never stall (PROG)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-PROG-1 | A lab-run job publishes a progress tree with the stages data, preflight, tuning, fit, survival, verdict and benchmark planned up front, trials counted under tuning and one step per survival test. | must | existing | `lab/survival/base.py:93-114` (survival steps), `docs/design/live-progress.md` (tree), `tests/integration/app/test_lab_run_progress.py:18,63` |
| REQ-LAB-PROG-2 | The trials recorded so far can be read while the run goes on (`GET /api/lab/runs/{job_id}/trials`), and the Lab page lists them as "Trials so far". | must | existing | `api/routers/lab.py:85-96`, `web/src/app/pages/lab/lab.page.html:178-200` |
| REQ-LAB-PROG-3 | The progress bar never moves backwards while a job runs. | must | existing | `lab/survival/base.py:94-96` (planned weights), `tests/integration/app/test_lab_run_progress.py` (fraction samples) |
| REQ-LAB-PROG-4 | A lab run, sweep or backtest can be cancelled: a queued job never starts, a running one stops before its next trial or test (a backtest within one bar, a sweep between tasks), and trials already run stay counted. | must | existing | `app/lab.py` `LabService.__init__` (`cancellable=True` for lab runs, backtests and sweeps), `backtest/engine.py` `_simulate` (`checkpoint()` every bar), `core/cancel.py`, `tests/unit/test_lab_trial_sink.py:129`, `tests/unit/test_job_cancel_memory.py::test_a_running_backtest_job_stops_within_seconds_of_a_cancel`. Before 2026-12-08 a running backtest could not be cancelled. |
| REQ-LAB-PROG-5 | A running lab run writes a heartbeat every quarter lease, so the reaper never closes a run that is still going. | must | existing | `lab/runner.py:372-387`, `tests/unit/test_lab_run_reaper.py:97` |
| REQ-LAB-PROG-6 | An offloaded job whose worker sends no heartbeat for `lease_seconds` (default 120) is failed or requeued, and the `lab_queue` health check reports it. | must | existing | `lab/offload/settings.py:38-41`, roadmap 14.9, `tests/unit/test_lab_offload_health.py` |
| REQ-LAB-PROG-7 | The progress view shows time left: a step ETA once a counted step has done at least 2 units and run 20 s, an overall ETA once the job is 3% done and has run 60 s, and no ETA before that or while the active step is indeterminate. | should | existing | `docs/design/live-progress.md:85-90`, `app/jobs.py:158-162` (`eta_seconds`, `eta_basis`), `web/src/app/shared/ui/live-progress.ts`, used by `web/src/app/pages/lab/lab.page.html:160`. The draft marked this new in error. |
| REQ-LAB-PROG-8 | A running job with a fresh heartbeat whose tree has not moved for the larger of 2 minutes and 3 times the active step's average seconds per unit shows "Nothing has moved for N min" with Cancel when allowed. A job with no heartbeat for 60 s shows "No word from this job for N min. The server may have restarted." | must | existing | `docs/design/live-progress.md:96,279,297-299`, `web/src/app/shared/ui/live-progress.ts:743-751`. The draft marked this new in error. |
| REQ-LAB-PROG-9 | A result that fails to load after a job succeeded is shown inline with Retry, and a stale load never clears the spinner of a newer job. | must | existing | `web/src/app/pages/lab/job-follower.ts:1-58`, `web/src/app/pages/lab/job-follower.spec.ts` |
| REQ-LAB-PROG-10 | A trader who leaves the Lab page and comes back, or opens it on another device, finds the running job again with its live progress and trials. | must | partial | Jobs are stored server side and listed on the Jobs page (`web/src/app/pages/ops/jobs.page.ts`). `lab-memory.ts` keeps form state locally. Not verified that `/lab` re-attaches to a running job on another device. |
| REQ-LAB-PROG-11 | When a lab run, sweep or verify that ran longer than a set time (default 2 minutes) finishes, the owner gets one notification (web push or Telegram, by their settings) with the verdict in words and a link. | should | new | No job-finish notification found in `app/lab.py` or `app/jobs.py`. Interaction with the notify and telegram areas. |
| REQ-LAB-PROG-12 | The trials view gives a column only to the settings the search varied, each with a mark for where its value sits in the search range, and shows the settings every trial shared once, in a closed group by area. Values read in words (On, Off, 1.4%, 2.78x, tags for lists), the score names its objective, the best trial is pinned first with scores high to low, and a row opens to show all its settings. On phones each trial is a card. The Lab history run page uses the same view. | must | existing | `app/trial_settings.py`, `web/src/app/shared/lab-results/trials-table.ts`, `web/src/app/shared/lab-results/trial-settings.spec.ts`, `tests/unit/test_trial_settings.py` |
| REQ-LAB-PROG-13 | Each trial records the trades its backtest made, and when the scores cannot be told apart (no trades, all 0 with no counts, all equal) the trials view says why in words with what to try. | must | existing | `lab/objectives.py` (`n_trades`), state migration `077_lab_trial_trades.sql`, `tests/unit/test_lab_objective_trades.py`, `web/src/app/shared/lab-results/trials-table.spec.ts` |

## 10. Parallelism and offload (PAR)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-PAR-1 | Tuning trials, re-tuning survival tests and sweeps run on a process pool with `[lab.parallel] max_workers` (0 means every core), one DuckDB connection per worker and seeds set per task. | must | existing | P45, `config.py:614-616`, `tests/unit/test_lab_parallel.py`, `tests/integration/app/test_lab_wiring.py:170,199` |
| REQ-LAB-PAR-2 | With the offload executor on, the API queues lab runs, sweeps and Studio lab runs for a lab worker that reads a read-only lake snapshot and writes results to the same job rows. | should | existing | roadmap 14.9, `tests/integration/app/test_lab_offload_worker.py:66,80,94` |
| REQ-LAB-PAR-3 | A run that must fetch data first stays in process, so only the app writes to the lake. | must | existing | `tests/integration/app/test_lab_offload_worker.py:76`, CLAUDE.md DuckDB limits |
| REQ-LAB-PAR-4 | A remote lab worker uses a `lab_worker` token that only an admin can mint and that can do nothing else. | must | existing | `auth/policy.py` `LAB_WORKER`, `api/routers/lab_worker.py` |
| REQ-LAB-PAR-5 | Each trader may have at most 2 lab jobs running and 10 queued (a fairness cap, settable by an admin, admins exempt), and a job over the limit is refused with a plain reason, so one person cannot fill the queue for everyone. | should | existing | `src/stonks/app/lab_fairness.py`, the job runner start gate (`app/jobs.py` `set_start_gate`), the worker claim (`lab/offload/queue.py`), `[lab.fairness]`, `tests/unit/test_lab_fairness_and_alerts.py`; Owner LAB3 (2026-12-06) |
| REQ-LAB-PAR-6 | The in-app job pool runs at most `max_workers` (default 2) unlocked jobs at once, and the lab's process pool never starts more heavy processes than the configured cap, so the daily tick and the API stay responsive while research runs. | must | partial | `app/jobs.py:652,660-680` (pool), `config.py:614-616` (`[lab.parallel] max_workers`, 0 = every core). No test that a running lab job leaves the tick on time. Interaction with the production area. |
| REQ-LAB-PAR-7 | A queued lab job shows its place in the queue and the reason it waits ("2 jobs ahead", "waiting for a lab worker"). | should | new | No queue position in `Job` (`app/jobs.py`). |

## 11. Roles and multi-user (ROLE)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-ROLE-1 | Starting a backtest, lab run, sweep, signal IC or verify needs `lab.run`, which traders and admins have and viewers do not. | must | existing | `auth/policy.py:82`, `api/routers/lab.py:35-90`, `api/routers/lab_verify.py:20` |
| REQ-LAB-ROLE-2 | A lab run that registers its result needs `strategy.promote` (admin). | must | existing | `api/routers/lab.py:61`, `auth/policy.py` `STRATEGY_PROMOTE` |
| REQ-LAB-ROLE-3 | A job's result and live trials are visible only to its owner, and another user gets a 404. | must | existing | `api/routers/lab.py:91-96` (`jobs.get(job_id, principal)`), `tests/integration/app/multiuser/test_security_fixes.py` |
| REQ-LAB-ROLE-4 | The trial ledger is shared across traders, because trial counts are, and viewers cannot read it. | must | existing | `api/routers/ledger.py:33-35`, `tests/integration/app/multiuser/test_trial_ledger_api.py:113` |
| REQ-LAB-ROLE-5 | A failed run's raw error is shown to admins only, and everyone else sees the plain message. | must | existing | `tests/integration/app/multiuser/test_trial_ledger_api.py:92` |
| REQ-LAB-ROLE-6 | The shared ledger never shows who started a run to other traders. | must | existing | `app/trial_ledger.py:51-87` (`LedgerRunView` has no owner field), `lab_runs` has no owner column (`store/migrations_sqlite/008_lab_trials.sql`). The draft marked this new. See ROLE-8 for the admin view.; Intent review (was should) |
| REQ-LAB-ROLE-7 | A viewer who opens `/lab` sees a short page saying lab runs need the trader role, with no form controls. | should | partial | The route permission map exists (`web/src/app/core/auth/route-permissions.gen.ts`). No viewer test of the Lab page was found. |
| REQ-LAB-ROLE-8 | An admin can see who started each ledger run, so misuse of shared compute can be traced. | could | new | Depends on REQ-LAB-LEDG-10. |
| REQ-LAB-ROLE-9 | The run form says that the hypothesis, premortem, tickers and window are visible to every trader in the shared ledger, before the trader writes them. | should | new | `app/trial_ledger.py:51-87` shows hypothesis and premortem to every trader. Privacy. |
| REQ-LAB-ROLE-10 | A trader can cancel their own lab jobs, and only an admin can cancel another user's job or a job that holds a lock lane. | must | existing | `app/jobs.py:709-710` (cancel on a lock lane needs an admin), `api/routers/lab.py:91-96` (owner-scoped job reads) |
| REQ-LAB-ROLE-11 | A disabled user's queued lab jobs are cancelled, and running ones finish but their results stay visible to admins only. | could | new | No handling found. Interaction with the accounts area. |
| REQ-LAB-ROLE-12 | A viewer sees lab results read-only, and the Run action is replaced by one line naming the role it needs and how to ask for it (REQ-UX-ROLE-10). | must | new | REQ-STRAT-UI-8 covers Studio only. Source: Intent review: NN/g H1 |

## 12. Console, phone and research clarity (UI)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-UI-1 | The Lab page opens on a simple test in plain words, and a first test needs only a strategy and tickers. | must | existing | `tests/e2e/test_journeys.py:302`, `tests/e2e/test_journeys_ux_lab.py:60` |
| REQ-LAB-UI-2 | Every lab journey (run, sweep, ledger, signal IC, research sessions) can be completed at 375x812 phone size, with hints on tap, nothing behind hover and tap targets of at least 44 px. | must | partial | `tests/e2e/conftest.py:6-7`, `tests/e2e/test_journeys_ux_lab.py:125`, `web/src/app/pages/lab/lab.page.scss:47,225`. The e2e suite runs at phone size, but no test checks the 44 px target size or the heatmap and trials table on a phone. |
| REQ-LAB-UI-3 | The lab result shows the verdict in words, each test's result with its plain note, the trial counts, the benchmark comparison, the preflight warnings and the heatmap with its plateau verdict. | must | existing | `web/src/app/shared/lab-results/lab-run-result.ts:31-58,137,143,200` |
| REQ-LAB-UI-4 | Every backtest and lab result is labelled as simulated research and is drawn only in the research colours, never brass and never with a PAPER or LIVE stamp. | must | partial | Rule in PRODUCT.md:41 ("Brass means real money"). No test checks lab pages for brass or a stamp. |
| REQ-LAB-UI-5 | Each backtest and lab result shows one plain line saying the figures are hypothetical, come from past data with modelled costs, and are not a promise of future returns. | must | new | `web/src/app/shared/lab-results/backtest-result.ts` has none. PRODUCT.md:47. [SEC marketing rule on hypothetical performance](https://www.sec.gov/files/rules/final/2020/ia-5653.pdf); Intent review (shown to people who did not build the strategy) (was should) |
| REQ-LAB-UI-6 | Each run in Lab history opens on a page with a summary and every setting it tried, and an unknown run says "No such lab run" with a link back. | must | existing | `tests/e2e/test_journeys_build_and_research.py:274-292` |
| REQ-LAB-UI-7 | A trader can compare two lab runs side by side (settings, trial counts, test results, equity against the benchmark). | could | new | QuantConnect and similar research tools offer run comparison. |
| REQ-LAB-UI-8 | The lab form shows when a strategy or window will need a long run (promotion preset, budget over 100, more than 50 tickers) and gives an estimate before the trader starts it. | should | new | Never-stall rule. [QuantConnect research guide](https://www.quantconnect.com/docs/v2/cloud-platform/backtesting/research-guide) |
| REQ-LAB-UI-9 | The Lab history and ledger pages have an empty state for a first-time user that says what a lab run is and offers one tap to run a starter strategy on the starter universe. | should | partial | `stonks starter install` and `users bootstrap` install starter strategies (CLAUDE.md). No empty-state test for `/lab/ledger` found. |
| REQ-LAB-UI-10 | A preflight error in the console names the fix: missing bars offer "Fetch data first" (`ensure_data`) to a trader, and an unknown universe links to Universes. | should | partial | Preflight messages are plain (`lab/preflight.py`), `ensure_data` exists (REQ-LAB-RUN-11). No link-to-fix found in `web/src/app/shared/lab-results/preflight-issues.ts`. |
| REQ-LAB-UI-11 | Lab pages pass the axe checks with no new violations, the heatmap and equity charts have a text or table alternative, and progress changes are announced to screen readers without stealing focus. | must | partial | `tests/e2e/test_accessibility.py:27,36,70,71` runs axe on `/lab`, `/lab/ledger`, `/lab/factors`, `/lab/research`. Text alternative and live-region announcement not verified. |
| REQ-LAB-UI-12 | Every number in a lab result has its unit and period (annualised Sharpe, CAGR in %, window dates), and a missing figure shows "n/a" with the reason, never 0. | must | partial | `web/src/app/shared/lab-results/result-figures.ts:98` uses `numOrNa`. Units and reasons not checked by a test. |

## 13. Interfaces (IFACE)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-IFACE-1 | CLI, API, MCP and console start lab runs, backtests, sweeps, signal IC and verify through the one service layer, with the same options and checks. | must | existing | `app/lab.py` `execute_lab_run`, `cli.py:1751,2119`, `mcp/tools/jobs.py:230,322,400,441`, `docs/mcp.md:195-198` |
| REQ-LAB-IFACE-2 | An MCP lab run that registers returns a preview first and needs an explicit confirm. | must | existing | `mcp/guards.py:63` `lab_registration_preview`, `tests/unit/test_mcp_guards.py` |
| REQ-LAB-IFACE-3 | Lab results are fetched from typed result routes that return 409 until the job has succeeded. | must | existing | `api/routers/lab.py:64-82` |
| REQ-LAB-IFACE-4 | MCP lab tools take the same option blocks as the API (walk_forward, mcpt, test_options, tuner_options, heatmap), and a test keeps them in step. | must | existing | `tests/integration/app/test_mcp_lab_options.py`, `tests/integration/app/test_mcp_lab_optuna_heatmap.py` |

## 14. AI research loop (RES)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-RES-1 | The assistant's research loop runs lab trials only under a trial and compute budget enforced in code, tags each run with its family and never registers a strategy. | must | existing | `assistant/research.py:1-23,93,198`, roadmap 22.9 |
| REQ-LAB-RES-2 | A research proposal without a hypothesis, premortem, class, window or budget is rejected and never runs. | must | existing | `assistant/research.py:212,259` |
| REQ-LAB-RES-3 | Only validation windows after the model's training cutoff count as evidence in a research session. | must | existing | `assistant/evals.py:534,664`, `tests/integration/app/multiuser/test_research_api.py`, roadmap 22.9 |
| REQ-LAB-RES-4 | A research session stopped part way counts its whole budget as failed trials. | must | existing | P2, `tests/unit/test_trial_family.py:47` |

## 15. Result states (STATE)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-STATE-1 | Each lab surface (run form, result panel, Lab history, ledger, ledger run, sweep, signal IC, verify) has a designed empty, loading, partial, error and success state, and a test checks each. | should | partial | Loading, retry and error exist for job results (`web/src/app/pages/lab/job-follower.ts`). Empty and partial states are not tested on every surface. |
| REQ-LAB-STATE-2 | A cancelled or timed-out run shows its partial result: the trials so far, the stages that finished and the words "Stopped before the verdict", never a verdict. | must | partial | Trials stay counted (REQ-LAB-LEDG-2). The result route returns 409 until success (`api/routers/lab.py:64-82`), so a cancelled run shows no partial result page. |
| REQ-LAB-STATE-3 | A result whose data has changed since the run (a later verify marked it moved, or the data fingerprint differs) is labelled stale with the date of the last verify. | should | new | Verify reports moved runs (REQ-LAB-REPRO-3, -5). No stale label on the result or ledger page. |
| REQ-LAB-STATE-4 | A run that is still going shows in the ledger with no verdict and the words "Running", and a run closed by the reaper shows "Stopped, no verdict" with its budget counted. | must | existing | `app/trial_ledger.py:44,64` (`robustness_of`, verdict null while running), `tests/unit/test_lab_run_reaper.py:45,52` |

## 16. Limits and performance (PERF)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-PERF-1 | A lab or backtest request takes at most a set number of tickers (default 1,000) and a window of at most a set length per interval (default 30 years daily, 2 years 1m), and refuses more in words before any job starts. | must | existing | `src/stonks/lab/governance.py` `check_request_limits`, `app/lab.py` `LabService.check_request_limits`, `[lab.limits]`, `tests/unit/test_lab_governance.py`; Owner LAB8: 1,000 tickers per run (2026-12-06) |
| REQ-LAB-PERF-2 | A `quick` lab run with budget 20 on 10 tickers and 2 years of daily bars finishes in under 2 minutes on the owner's home PC, and a `promotion` run on the same basket in under 30 minutes, measured by a benchmark that warns on a regression and does not block a release. | should | new | No lab benchmark found. Numbers are proposals for the owner (Open question 7).; Owner LAB7, PERF (2026-12-06) |
| REQ-LAB-PERF-3 | Progress reaches the console within 1 second of a change, and worker progress is sent at most 4 batches per second. | should | partial | `docs/design/live-progress.md:175` (4 batches per second). End-to-end latency not measured. |
| REQ-LAB-PERF-4 | The progress tree stays under its size cap however many trials or tests run, by folding finished children. | must | existing | `docs/design/live-progress.md:106-108` |
| REQ-LAB-PERF-5 | The ledger list pages its runs (default 50 per page) and the ledger run page pages its trials, so a class with 100,000 trials still loads in under 2 seconds. | should | partial | `app/trial_ledger.py:114` `runs(...)`. Paging and the time limit not verified. |
| REQ-LAB-PERF-6 | Finished lab jobs, their stored results and progress trees are kept for a set time (default 180 days) and then pruned, while the ledger rows they point to are kept forever. | should | new | No job retention found in `app/jobs.py` or `scheduling/config.py`. REQ-LAB-LEDG-9 keeps the ledger. |

## 17. Interactions with other areas (XAREA)

| ID | Requirement | Priority | Status | Evidence or source |
|---|---|---|---|---|
| REQ-LAB-XAREA-1 | Registering from the lab writes the strategy through `registry/` with status `shadow` or the starting status, and writes a `status_changes` row with the run id as the reason. It never makes a strategy active. | must | partial | `set_status` is the only status writer (CLAUDE.md, `registry/store.py`). Not verified that the run id is in the reason. |
| REQ-LAB-XAREA-2 | A lab run never writes orders, fills, positions or P&L of any portfolio, and the lab backtest uses only the simulated broker. | must | existing | `backtest/` `SimulatedBroker` (CLAUDE.md architecture), `portfolio/pipeline.build_orders` shared but called with the backtest broker. |
| REQ-LAB-XAREA-3 | A lab run reads the same factor and forecaster code as the tick, so a strategy behaves the same in the lab and in production for the same data. | must | existing | `portfolio/pipeline.build_orders` shared by tick, backtest and engine (CLAUDE.md). |
| REQ-LAB-XAREA-4 | Studio rule strategies and code strategies go through the same lab run, checks and ledger as catalogued strategies. | must | existing | `tests/integration/app/test_lab_offload_worker.py` (Studio lab runs queued), `lab/catalog.py` |
| REQ-LAB-XAREA-5 | The weekly `lab_verify` job and the in-app backfill never hold the lake write lane at the same time as a lab ensure step, and the lab waits rather than fails. | must | partial | `lake_write` lane (`app/jobs.py:16-25`). Waiting label is REQ-LAB-RUN-17. |
| REQ-LAB-XAREA-6 | A global operational halt or kill switch does not stop research, and lab pages never show a halt as if it applied to the run. | should | new | Halts are production only (`production/halts.py`). No test that lab runs continue during a halt. |
| REQ-LAB-XAREA-7 | A finished run with a passing verdict offers one next step on its result page: Register (On trial) for traders, or "Ask an admin to review" when promotion needs an admin. After registering, the page links to the strategy page, where Follow in paper is offered. A failing verdict says which test failed and offers no register step. | must | new | Register-from-lab is CLI and run-form based. No next-step link from result to follow was found.. Source: Intent review: journey lab to registry to paper |

## Conflicts resolved

- Shared ledger against private research. Trial counts must cover every trader's runs (P2), so the ledger stays shared (REQ-LAB-LEDG-6, REQ-LAB-ROLE-4). Results and live trials stay owner-only (REQ-LAB-ROLE-3). Owner names in the shared ledger are hidden from other traders (REQ-LAB-ROLE-6).
- Hypothesis before every run (P1) against fast exploration. P1 is enforced for registering runs and sweeps (REQ-LAB-RUN-12). Quick exploratory runs stay allowed without one, and they still count as trials.
- Never stall against long promotion runs. Long runs stay allowed, but they show their stage, ETA and stall warnings (REQ-LAB-PROG-1, -7, -8, all existing), warn before start (REQ-LAB-UI-8), and alert when progress stops for 30 minutes (REQ-LAB-RUN-13). The owner chose no hard wall-time limit.
- Shared ledger against privacy of ideas. Owner names stay hidden from other traders (REQ-LAB-ROLE-6), but hypothesis and premortem text are shared, so the form must say so (REQ-LAB-ROLE-9).
- Job retention against P2. Old jobs may be pruned (REQ-LAB-PERF-6), ledger rows never (REQ-LAB-LEDG-9).
- A crashing survival test. Today it ends the run as `error`, which counts the trials but loses the other tests' reports. REQ-LAB-RUN-9 keeps the verdict "fail" (a crash never passes) and keeps the other reports.
- Lockbox against the existing validation window. The validation window stays the tuning holdout. The lockbox (REQ-LAB-DATA-12) is a separate final window, so the existing tests do not change.
- Sweep ranking. Raw ranks mislead after many strategies (P3). The adjusted score leads, and the raw score is shown beside it (REQ-LAB-SWEEP-4).

## Out of scope

- Factor library, factor tear sheets and the factor bench: the factors area.
- Options backtests and payoff: the options area.
- Strategy Studio rule building and code strategies: the Studio area. Its lab runs follow this file.
- Go-live stages, paper soak and promotion governance beyond the survival evidence: the registry and live areas.
- Ingest, backfill and universes beyond the lab's preflight and ensure step: the data area.
- Model retraining and version swaps (`lifecycle/`): the model lifecycle area.


## Critic pass (2026-12-06)

- Status fixes: PROG-7 and PROG-8 were marked new, but ETA and stall warnings exist (`docs/design/live-progress.md`, `web/src/app/shared/ui/live-progress.ts`). ROLE-6 was new, but the ledger shows no owner at all. LEDG-7 cited only the roadmap and now cites `api/routers/exports.py`. RES-3 cited only the roadmap and now cites code and a test. UI-2 is partial: the 44 px target and phone views of the heatmap are not tested.
- Priority fix: RUN-13 is should, not must, because the existing stall and heartbeat warnings cover the never-stall rule today.
- Added: result states (STATE), limits and performance (PERF), interactions (XAREA), restart recovery, registry write failure, waiting for the write lane, ledger immutability and actor, accessibility, first-time empty state, request limits and notifications on finish.
