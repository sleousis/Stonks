# Live job progress

Design for live, nested progress on every background job. The owner asked: "You should be able to see in the UI the progress of the run live, with percentage and task description and step description and sub task description and so on."

Status: design. Build lanes are in section 10.

## 1. Problem Statement

A job today has one `progress` float and one `progress_message` (`app/jobs.py` `JobStore.set_progress`, `JobContext.progress`). Handlers call it two or three times. A real S&P 500 lab run (promotion preset, 20 tuning trials, 729 tickers) showed 5% "tuning" for hours, because:

- `LabRunner._run` (`lab/runner.py`) reports nothing between "tuning" (5%) and "registering" (95%).
- `evaluate_candidates` and `lab/parallel.run_tasks` know when each trial ends but tell nobody except the trial sink.
- `run_tasks` calls `on_result` in task order, so a slow trial 0 hides trials 1 to 19 that already finished.
- Survival tests (`permutation`, `walk_forward`, `cpcv`, `stress`, `vs_random`, `perturbation`, `_reruns`) fan out through `run_tasks` and report nothing.
- Work inside a pool worker (a backtest over 729 tickers, the folds of one trial) has no channel back to the job.
- Trials are written to `lab_trials` as they finish (P2), but no API reads them for a running job, because nothing links a job id to its `lab_runs.id`.

The flow starts when a person starts any long job (lab run, ensure, ingest, sweep, backfill) and ends when they read its outcome. The person must be able to tell at any moment: how far it is, what it is doing now down to the sub-task, roughly how long is left, and whether it is still alive.

### Goals

1. One hierarchical progress model behind `JobContext`, used by every job kind, and by the in-app backfill which runs outside the job runner.
2. Deep code reports without new parameters: an ambient step API (a `ContextVar`, like `trial_sink`), a no-op when nothing listens, so the CLI, tests and the lab worker pay nothing.
3. Work in pool worker processes reports back to the job.
4. Writes are throttled (at most 2 per second per job) and never fail or slow the job.
5. Backward compatible: `ctx.progress(fraction, message)`, `Job.progress`, `Job.message` and the SSE `JobEvent` keep working for every current caller.
6. One reusable console component, used wherever a job is shown, on desktop and phone.

### Non-goals

- Pausing or resuming a job. Cancel stays what it is (cooperative, cancellable kinds only).
- Changing what a job computes, its seeds or its results. Progress is observation only (P2 trial records are unchanged).
- A progress bar in the CLI. The ambient API makes it a small later change (a stderr sink).

## 2. Progress model

### 2.1 Tree

A job's progress is a tree of steps. The root is the job. Any step can hold child steps, to any depth.

| Field | Type | Meaning |
|---|---|---|
| `key` | str | Stable id within the parent (`tuning`, `trial-7`, `test-permutation`). Path of keys addresses a node. |
| `label` | str | Plain words for people ("Tuning", "Trial 7", "Permutation test"). |
| `status` | `pending` `running` `done` `failed` `cancelled` `skipped` | `pending` steps are planned but not started. |
| `done` | int | Units finished. |
| `total` | int or null | Units planned. Null means the step cannot count (indeterminate). |
| `unit` | str or null | Singular noun for the unit ("trial", "fold", "ticker", "permutation", "batch", "day"). |
| `weight` | float, default 1 | Share of the parent's work relative to its siblings. |
| `fraction` | float 0..1 | Rolled-up completion (2.2). Computed, never set by reporters. |
| `started_at`, `finished_at`, `updated_at` | ISO time | `updated_at` is the last time this node or a descendant moved. |
| `eta_seconds` | float or null | Time left in this step (2.3). |
| `detail` | str or null | One short line of context ("AAPL.US", "2015-01 to 2019-12"). |
| `hidden_done` | int | Finished children pruned from the stored tree (2.5). |
| `children` | list | Child nodes, in plan order. |

The tree is wrapped in a `JobProgress` document:

| Field | Meaning |
|---|---|
| `root` | The tree. |
| `fraction` | `root.fraction`. Also written to `jobs.progress`, so old clients see a moving bar. |
| `eta_seconds`, `eta_basis` | Overall time left and how it was found: `step` (counted units), `rough` (elapsed time over fraction) or null (not shown). |
| `active_path` | The chain of running nodes from the root's first child to the deepest running leaf: `{key, label, done, total, unit, detail}` each. The console's task, step and sub-step lines. |
| `updated_at` | Last change anywhere in the tree. |
| `alive_at` | Last heartbeat of the process running the job (2.4), whether or not anything moved. |
| `version` | Schema version, `1`. |

`jobs.progress_message` becomes the active path joined into one sentence ("Tuning: 6 of 20 trials, 2 of 5 folds"), so the old message field stays useful. It counts units done, the same words as the console lines, so the sentence and the bar never disagree.

### 2.2 Roll-up

A node's `fraction`:

1. `done`, `skipped`: 1. `pending`: 0.
2. A node with children: the weighted mean of its children's fractions, over every planned child (pending children count as 0). A finished child pruned into `hidden_done` counts as 1 with the weight of the remaining siblings' mean.
3. A node with no children and a `total`: `done / total`, capped at 0.99 until the node finishes.
4. A node with no children and no `total`: 0 while running.
5. A legacy call `ctx.progress(f, message)` sets a floor on the root: `root.fraction = max(rolled_up, f)`, and `message` becomes the root's `detail`. With no steps at all the tree is just the root, so old handlers behave exactly as today.
6. While the job runs, `root.fraction` is never below the highest value a snapshot already showed. A step that runs again or a later plan makes the sum smaller, and the bar waits. A stage that repeats the same work (a robustness test with several periods) counts its repeats (`run_tasks`), so its bar moves with the work.

Parents plan their children up front with weights (`plan`), so the overall percent does not jump when a later stage starts. Weights are estimates of cost, not promises. Section 4 gives the defaults.

A node with children and a `total` (tuning: 20 trials, with the running trials as children) uses `done / total` for finished units plus the running children's fractions as partial units: `(done + sum(running child fraction)) / total`. This is how "trial 7 of 20, fold 3 of 5" moves the bar inside a trial.

### 2.3 ETA

- **Step ETA.** For a node with `total`, once `done >= 2` and the step has run at least 20 s: `elapsed / units_done * units_left`, where partial units from running children count. Shown on that step's line.
- **Overall ETA.** Elapsed job time times `(1 - f) / f`, shown only when `f >= 0.03` and the job has run at least 60 s. `eta_basis = rough` because stage weights are estimates. When the current top-level stage is the last weighted stage and has a step ETA, that ETA is used and the basis is `step`.
- Rounded for display: under 1 min "under a minute", under 1 h whole minutes, then hours and minutes ("about 2 h 10 min"). Never a seconds countdown.
- No ETA while any node on the active path is indeterminate and has run less than its siblings' average, and none at all for a job that has not started.

### 2.4 Writing and heartbeat

- Reporters change an in-memory `ProgressTracker` (lock-guarded, no I/O). `advance()` in a hot loop costs one lock and an int add.
- One `ProgressWriter` thread inside `JobRunner` serves every running local job: every 1 s it serializes each tracker that changed and writes `progress`, `progress_message`, `progress_json` in one `UPDATE ... WHERE id=? AND status='running'`. That is at most 1 write per second per job (it was 2 before performance plan row 2, and each write takes the state write lock). Job rows use a `synchronous=NORMAL` connection. A read of one job this process runs (`JobStore.get`, which the event stream uses) takes the live tracker over the row, so a change reaches the console within 0.25 s in a pool worker plus 0.5 s in the event stream (REQ-LAB-PERF-3).
- Every 15 s it writes `alive_at` for each running job even when nothing changed. This separates "busy on a long unit" from "the process is gone".
- A failed write is logged once per job per minute and retried at the next tick. It never raises into the handler (same contract as `JobContext.progress` today).
- The worker-side reporter in pool processes (section 3) coalesces too: at most 4 messages per second per worker.

### 2.5 Size cap

The stored document stays under 64 KB:

- Per parent: once a parent holds more than 12 children, its oldest finished children are removed and counted in `hidden_done`, keeping running, pending and failed children and the last 3 finished. A parent with a short plan (the lab run's stages) keeps every step, so a finished run still shows each stage's time. The removed children's weight is kept exactly, so pruning never moves the bar.
- Per step: a step at depth 2 or deeper (a trial, a robustness test) that finishes `done` drops its own children. Its line and timing stay; its inner steps (loading data, simulating, computing metrics) would only make a finished run's tree long. A failed step keeps its children so the failure can be traced.
- If the document is still over the cap, the snapshot trims harder in this order: keep only the last 3 finished children everywhere, then drop the subtrees and details of steps that are not running, then keep only the stages and the active path.
- Depth beyond 6 is folded: deeper steps update their depth-6 ancestor's `detail` instead of adding nodes.
- `label` up to 80 characters, `detail` up to 120, cut with an ellipsis.

### 2.6 On finish

`JobStore.finish` writes a frozen document in the same `UPDATE` as the status:

| Job ends | Running nodes | Pending nodes | ETA |
|---|---|---|---|
| `succeeded` | `done` | `skipped` (register when the verdict failed) | cleared |
| `failed` | `failed` on the active path | stay `pending` | cleared |
| `cancelled` | `cancelled` | stay `pending` | cleared |

The frozen tree keeps every step's start and finish time, so a finished run shows where its time went. `recover_interrupted` leaves the JSON as is; a read closes a terminal job's stored tree by the same table (so a job failed by `recover_interrupted` shows its running steps as `failed`, and a remote worker's last heartbeat tree of a job that succeeded shows them `done`). The offload queue's release and requeue (`lab/offload/queue.py`) clear `progress_json` along with `progress`.

### 2.7 Storage

State migration `064_job_progress.sql` (next after 063; renumber at merge if another lands first):

```sql
ALTER TABLE jobs ADD COLUMN progress_json TEXT;
ALTER TABLE lab_runs ADD COLUMN job_id TEXT;
CREATE INDEX IF NOT EXISTS idx_lab_runs_job ON lab_runs(job_id);
```

`updated_at` and `alive_at` live inside the JSON. `lab_runs.job_id` links a running job to its trials (section 5).

### 2.8 Python API

New dependency-free module `src/stonks/core/progress.py` (`core/` stays vendor free):

```python
tracker = ProgressTracker(clock=SystemClock())     # thread-safe tree

with tracking(tracker):                            # binds the ambient root (ContextVar)
    with step("tuning", "Tuning", total=20, unit="trial", weight=45) as tuning:
        ...
        tuning.advance()                           # one unit done
    current().detail("AAPL.US")                    # innermost running step

plan([("preflight", "Checking data", 1), ("tuning", "Tuning", 45), ...])
# declares upcoming children of the current step as pending

tracker.snapshot() -> dict                         # the JobProgress document
tracker.apply(messages, at=handle)                 # merge worker messages (section 3)
```

As built (lane A):

- `step(key, label=None, *, total, unit, weight, detail, tracker=None)` returns a context manager; `with ... as s` gives a `StepHandle`. `tracker=` opens it under that tracker even when none is bound (what `ctx.step` uses).
- `StepHandle`: `advance(n=1)`, `update(done=, total=, unit=, label=, detail=)`, `detail(text)`, `plan(items)`, `child(key, label, ...)` (a started child without ambient binding, closed with `finish(status)`), `child_status(key, status)` (skip a planned step), `finish(status="done")`, `skip()`, `fail()`, `apply(messages)` (graft under this step's `task-{i}` children), and `active` (False on the no-op handle).
- `tracking(tracker)` binds a tracker's root, `bound(handle)` binds any handle (for work handed to another thread), `current()` and `plan(items)` act on the bound step. Items are `(key, label)` or `(key, label, weight)`.
- `ProgressTracker(clock=None, *, label="Job")`: `start(label)`, `floor(fraction, message)` (the legacy call), `beat()` (moves `alive_at` only), `freeze(outcome)`, `snapshot()`, `apply(messages, at=None)`, `version` (moves on every change).
- `WorkerReporter(send, *, clock=None, min_interval=0.25)` is a `ProgressTracker` for a pool worker: its top-level `task-{i}` steps are tasks, and `send` receives `list[WorkerMessage]` batches.
- `freeze_snapshot(doc, outcome)` closes a stored document; `progress_sentence(doc)` is the one-sentence message.

- `step()` with no tracker bound returns a no-op handle. Library code calls it freely.
- A step that exits by exception is marked `failed` (or `cancelled` for `JobCancelled`) and re-raises.
- `ContextVar` does not cross into `ThreadPoolExecutor` threads. Code that hands work to a thread pool wraps the call in `contextvars.copy_context().run`.
- `JobContext` gains `tracker`, `step(...)` (shorthand for the ambient call) and keeps `progress(fraction, message)`. `JobRunner` binds `tracking(ctx.tracker)` around every handler, so all handlers and everything they call report into their own job.
- `Job` gains `progress_tree: JobProgress | None` (single reads and events), `steps: list[ProgressStep]` (the active path, on every read including lists), `cancellable: bool` and `cancel_requested: bool`, so the console knows when to show Cancel without a hard-coded kind list.

## 3. Worker processes

`run_tasks` uses a `spawn` process pool and forbids nested pools. The bridge:

1. When a tracker is bound, `run_tasks` creates a `multiprocessing` queue from the same spawn context and passes it through `initargs` to `_init_worker`. Tasks and results stay as they are.
2. In the worker, `_init_worker` binds a `WorkerReporter` as the ambient tracker. Each task runs inside `step(f"task-{i}", ...)` keyed by its index, so whatever the task reports (a backtest's days, a walk-forward's folds, a nested serial `run_tasks`) lands under that task's node.
3. The reporter sends coalesced messages: `(task_index, path, op, done, total, label, unit, detail, weight)`, at most 4 batches per second per worker, and always the final state of a task. A change held back by the interval goes out when the interval ends, even if nothing else moves. `op` is the node's status (`pending`, `running`, `done`, `failed`, `cancelled`, `skipped`), and each message carries the node's whole state, so the parent can apply them coalesced and out of order. A task that reports nothing inside itself sends nothing. `WorkerMessage.encode()` gives a plain tuple and `WorkerMessage.decode()` reads one back.
4. In the parent, a drain thread reads the queue and calls `tracker.apply`, grafting the message under the parent step's `task-{i}` child. The thread stops after the pool closes and the queue is empty.
5. Unit counting uses `Future.add_done_callback`, not the ordered `on_result` loop, so the count moves as soon as any task finishes. `on_result` keeps its in-order contract for the trial sink and P2 records.
6. `run_tasks` gains optional `label` and `unit` arguments. With a bound tracker it opens one step (`total=len(tasks)`) around the pool, so every caller gets progress by naming its unit. Callers that pass nothing get "task".
7. The serial path (`workers <= 1`, in-process trials) uses the same step and advances after each task.

Remote lab workers (`lab/offload/remote_worker.py`) run the job under their own tracker and send `tracker.snapshot()` in the heartbeat body next to `progress` and `message`. `LabWorkQueue.worker_progress` stores it as `progress_json`. The server never merges a remote tree with a local one.

## 4. Where each job reports

Labels below are the strings reporters pass. Weights are relative to siblings.

### 4.1 Lab run (`lab_run`, `studio_lab_run`)

`execute_lab_run` (`app/lab.py`) and `LabRunner.run` (`lab/runner.py`) plan the root:

| Key | Label | Weight | Children and units |
|---|---|---|---|
| `ensure` | Fetching missing data | 4, only when ensure runs | The chained `lab_ensure` job's tree, mirrored by reading that job's `progress_json` each second while waiting (`_ensure_first`). |
| `data` | Loading data | 2 | `prepare_dataset`, reference tickers. Indeterminate. |
| `preflight` | Checking data | 1 | Indeterminate; `detail` names the check. |
| `tuning` | Tuning | 45 | `total` = budget, `unit` trial. Running trials are children `trial-{i}` labelled "Trial {i+1}", each with what the objective reports: `fold` for `cv_*` objectives, `day` inside a backtest, `ticker` batches where a strategy fits per ticker. Optuna batches advance the same step. |
| `heatmap` | Parameter heatmap | 10, only with `--heatmap` | `total` = cells, `unit` cell. |
| `fit` | Fitting the best settings | 2 | Indeterminate or `day`. |
| `survival` | Robustness tests | 44 | One child per test, in the order `SurvivalSuite.run` runs them, `key` the test id, `label` the test's display name, `weight` the test's `progress_weight` (default 1; `permutation`, `walk_forward`, `walk_forward_permutation`, `cpcv`, `mc_trades`, re-tuning MCPT 4; `stress`, `vs_random`, `perturbation` 2). Inside: `permutation` "Permutation {i} of {n}", `walk_forward` folds, each fold's re-tuning trials, `cpcv` paths, `stress` scenarios, `vs_random` random strategies, `_reruns` reruns. |
| `verdict` | Deciding the verdict | 1 | Instant. |
| `register` | Putting it on trial | 1 | `skipped` when the verdict failed and `register_if_passes` is set. |

`LabRunner` takes the job id and passes it to `LabRunSpec`, so `lab_runs.job_id` is set when the run is pre-registered.

### 4.2 Other jobs

| Job kind | Steps |
|---|---|
| `backtest`, `studio_backtest`, `options_backtest` | "Loading data", then "Simulating" with `unit` day (`backtest/engine.py` loop advances per bar), then "Computing metrics". Options: "Running the validation checks" with `unit` check. |
| `lab_sweep` (`app/sweep.py`) | "Sweeping" with `total` = combinations, `unit` combination; each running combination shows its backtest days. |
| `lab_ensure`, `universe_ensure`, universe refresh kinds (`app/universes.py`) | "Finding members" (indeterminate), "Checking coverage" (`unit` ticker), "Fetching" (`DataEnsurer.ensure`, `total` = tickers with gaps, `unit` ticker, `detail` the ticker and range), "Writing" (`unit` batch). |
| `ingest` (`app/ingest.py`, `ingest/pipeline.py`) | "Listing tickers" when by exchange, then "Fetching" `unit` ticker with `detail` the ticker, then "Checking quality" and "Writing" `unit` batch. Failed tickers stay soft fails and show in `detail` ("3 failed so far"). |
| `signal_ic` (`app/signals.py`, `lab/signal_eval.py`) | "Scoring signals" `unit` date or ticker through `run_tasks`. |
| `factor_tearsheet` (`app/factors.py`) | "Computing the factor" `unit` date, "Building the tearsheet". |
| `factor_bench` (`app/factors.py`) | "Finding the names", "Reading prices", "Scoring the factors" `unit` factor, "Comparing the factors". |
| `screen_run` (`app/screener.py`) | Its existing fraction callback becomes a "Screening" step with `unit` ticker. |
| `lab_verify` (`app/lab_verify.py`) | "Verifying" `unit` run, each run's rescore inside. |
| `model_retrain` (`app/model_versions.py`, `lifecycle/retrain.py`) | "Retraining" `unit` model through `run_tasks`. |
| `assistant_research` | Its trial callback becomes "Research trial" steps. |
| `tick` (`app/ticks.py`, `production/tick.py`) | "Signals" `unit` strategy, "Portfolios" `unit` portfolio, "Model books", "Hooks". |
| `backup`, `restore` | "Copying the lake", "Copying state", "Verifying". Indeterminate steps. |
| `calendar_refresh`, `backfill_topup` | "Refreshing" with `unit` source or phase. |
| In-app backfill (`app/backfill_job.py`, not a runner job) | Its own `ProgressTracker`: one step per phase with `total` = units, `unit` unit, `detail` the call budget left today ("4,120 of 100,000 calls left"). Exposed as `progress: JobProgress` on `BackfillStatusView`. |

Any handler not listed keeps working through the legacy call and gets a bar with its message.

## 5. API

| Route | Change |
|---|---|
| `GET /api/jobs/{id}` | `Job` with `progress_tree`, `steps`, `cancellable`, `cancel_requested`, `server_time`. |
| `GET /api/jobs` | `Job` with `steps` but `progress_tree` null, to keep lists light. Every `Job` read also carries `eta_seconds`, `updated_at` and `alive_at` from the tree. |
| `GET /api/jobs/{id}/events` | The existing SSE stream. The change snapshot becomes `(status, progress, message, cancel_requested, updated_at, alive_at)`. `JobEvent` gains `progress_tree`, `steps`, `eta_seconds`, `updated_at`, `alive_at`, `server_time`, `cancellable`, `cancel_requested`. A heartbeat-only change sends a light `beat` event: a `JobEvent` with `progress_tree` null and `steps` empty, whose `alive_at` and `server_time` are what matter. Auth is unchanged: bearer or the job-scoped stream token. |
| `GET /api/lab/runs/{job_id}/trials` | New (`getLabRunTrials`). The trials recorded so far for the lab run of that job: `{job_id, run_id, status, trials: [LabTrialView], total_planned, best_index}`; each trial has `trial_index`, `params`, `score`, `n_bars`, `n_trades` (round trips in the train window, null for runs recorded before it was counted), `status`, `seed` and `finish_order`. Ordered by `trial_index`. Beside the trials (`app/trial_settings.py`, also on `GET /api/lab/ledger/{run_id}`): `objective` and `objective_label`, the strategy's `parameters` (with each setting's `group` and `unit`), `tuned` (settings the spec marks tunable or that differ between trials, in spec order), `fixed` (settings every trial that ran shared) and `score_note` (`no_trades`, `some_no_trades`, `all_zero`, `all_equal` or null) so the console can say why the scores cannot be told apart. Same ownership rules as `getLabRunResult` (another user's job is a 404, so is a job of another kind). Empty list with `run_id` null before the run is pre-registered. Permission `READ`. |
| `GET /api/ingest/backfill/status` (existing route, `api/routers/ingest.py`) | `BackfillStatusView.progress`. |
| `POST /api/lab-worker/.../heartbeat` (existing) | Optional `progress_tree` in the body. |

The live channel stays SSE with the existing 1 s poll fallback in `JobsService`. The server polls the row every `sse_poll_seconds`; a job this process runs is read from its live tracker, so the writer's 1 s throttle only bounds jobs read from another process.

## 6. Console journey

### 6.1 User Context & Variations

| Who or where | What changes |
|---|---|
| Trader on desktop, lab page | Full component under the run form, active path only ("Show all steps" closed), trials table below it. |
| Trader on a phone | Bar, percent, ETA and the active path lines. The full tree sits behind "Show all steps". Trials table becomes cards. |
| Admin on the Jobs page | Sees every user's jobs; others see their own. Cancel on ops kinds needs admin (unchanged rule). |
| Viewer role | Sees progress; no Cancel. |
| Remote lab worker runs the job | Same view. The step line notes "on worker {name}" in the root `detail`. |
| Backfill page | Same component fed from `BackfillStatusView.progress`; its own pause and resume stay where they are. |
| Old server or old job with no tree | Component falls back to today's bar and message. |

### 6.2 Screen-by-Screen Flow

**Start.** The person starts a job from its page. The page shows the component in its queued state at once, so the click has a visible result before the first event.

**Running, followed.** The component exists so a person can answer "how far, what now, how long, is it alive" in one glance. Lines from top to bottom: the job's label and status pill, the overall bar with percent and ETA, then one line per level of the active path (task, step, sub-step, deeper levels folded into the last line), then "Updated 4 s ago". A disclosure "Show all steps" opens the full tree. Cancel sits in the actions slot when `cancellable` and the person may cancel.

**Lab run while tuning.** Below the component, "Trials so far" lists finished trials and marks the best so far. It reloads when the tuning step's `done` changes, never on a timer of its own. A trader can judge whether the search is going anywhere before it ends. The view (`shared/lab-results/trials-table.ts`, also on a Lab history run):

- Only the settings the search varied get a column, each with a small mark for where the value sits in its search range. The settings every trial shared show once, above the table, in a closed group "Same for every trial: 33 settings", by area.
- Values read in words: On and Off, fractions as percents (1.4%), multiples with an x (2.78x), three significant digits, lists as tags. A column gets one more digit when two different values would read the same.
- Score names its objective (Sharpe) and has a small neutral bar. Scores sort high to low and the best trial is pinned first, tagged "Best so far" while the run goes and "Best" after.
- A note says why the scores cannot be told apart: no trades in the train window, all 0, or all equal.
- A row opens to show all its settings by area. On phones each trial is a card with the tuned settings as a list and an "All settings" button.
- With 5 or more scored trials whose scores differ, "By setting" shows one small chart of score against each tuned setting, with "Show as table" back.

**Stalled.** When nothing moved for a while the updated line turns into a warning note (section 7). The person can keep waiting, cancel when allowed, or open the full tree to see which unit is slow.

**Cancel.** Pressing Cancel calls the existing route. The component shows "Stopping after the current step" until the job ends `cancelled`. The frozen tree shows how far it got.

**Finished.** The bar is replaced by the outcome line. The tree stays available as "Where the time went", listing each step with its duration. On failure the failed step is open and highlighted in the loss tone, with the job error under it.

**Jobs page.** New page `/ops/jobs` (named "Jobs" in Operations): running jobs first, then the last finished ones, each row compact (label, status, thin bar, percent, the deepest active line, ETA). Opening a row discloses the full component inline in the row (no modal). Lists poll every 2 s while any row is running, through `shared/auto-refresh.ts`.

**Coming back.** A person who leaves and returns to the lab page or the Jobs page sees the live state at once (the GET carries the tree), then the stream takes over. A job that finished while they were away shows its outcome and frozen tree.

### 6.3 Interaction Specifications

| Moment | Change | Timing |
|---|---|---|
| New fraction arrives | Bar width eases to the new value | 320 ms, shared ease, transform only (`scaleX`). Zero under reduced motion. |
| Active step changes | New line text replaces the old with an opacity crossfade | 150 ms. Zero under reduced motion. |
| Indeterminate step | Bar segment for that step shows a static hatched fill, no moving shimmer | none |
| "Updated N s ago" | Re-rendered from `updated_at` | every 1 s, text only |
| Stall check | Client side, from `updated_at` and `alive_at` | every 5 s |
| Screen reader announcement | Polite live region announces the active step when a task or step line changes, at most once every 10 s; never percent changes | coalesced |
| Progress bar | `role="progressbar"`, `aria-valuenow` percent, `aria-valuetext` "42 percent. Tuning, trial 7 of 20" | on change |
| Show all steps | Disclosure button with `aria-expanded`; tree as a nested list | instant |
| Cancel | Button busy and disabled after press until the response | until response |

### 6.4 Visual rules (DESIGN.md)

- Percent, counts ("7 of 20" figures), durations and ETA in Martian Mono with tabular digits. Labels in Archivo.
- Bar fill is cobalt (Stonks acting). Failed step tone is loss red. Stall note is the orange warning tone with a hairline all round. No brass anywhere, since no job moves money. A tick job on a live book still uses cobalt; the LIVE stamp elsewhere on the page carries the money signal.
- The component is a section with hairline rows, not a card. The tree is indented 16 px per level, rows 36 px on desktop and 44 px on touch, status shown by a small glyph plus a text label for screen readers (done, running, waiting, failed, stopped, skipped).
- On a phone nothing scrolls sideways: long labels and details wrap; counts and durations sit on a second line under 360 px.
- No text under 12 px.

## 7. State inventory

| State | Where | What the person sees | What they can do | Recovery and timing | Severity |
|---|---|---|---|---|---|
| Process gone | Any running job | Warning note: "No word from this job for {n} min. The server may have restarted." Bar frozen. | Reload the page, open Jobs | Shown when `alive_at` is older than 60 s. Cleared when a beat arrives. After a restart `recover_interrupted` fails the job and the failed state takes over. | Critical |
| Stream lost | Any followed job | Nothing changes for the person; the client polls every 1 s. "Updated" keeps counting from `updated_at`. | Nothing needed | Existing SSE to poll fallback. After 3 failed polls: "Lost contact with the server. Retrying." with Try again. | Critical |
| Stalled but alive | Any running job | Warning note: "Nothing has moved for {n} min. {Unit label} {i} is still running." | Wait, open all steps, cancel when allowed | Shown when `now - updated_at` exceeds the larger of 2 min and 3 times the active leaf's average seconds per unit, while `alive_at` is fresh. Cleared on the next change. | Major |
| Stalled (server mark) | A running cancellable job (lab runs) | Tag "Stalled" next to the percent and the note "Stalled for {n} min in {step}. Cancel it, or run it again." The ETA is hidden. The Jobs page row says the same. | Cancel, or "Cancel and run again" on the Lab page | The server sets `stalled_since` and `stalled_step` on the job and on every event (beats too) once nothing moved for `[production.health] stalled_lab_job_minutes` (30). It outlives a reload. A cancel also interrupts the lake query the job is in (P49). | Major |
| Cancel requested | Cancellable running job | "Stopping after the current step." Cancel disabled. | Wait | Clears when the job ends `cancelled`. | Major |
| Not cancellable | Ticks, ingests, backups | No Cancel button. Under all steps: "This job cannot be stopped part way." | Wait | none | Minor |
| Queued | Any job | Pill "queued", line "Waiting for a worker" plus the lane when it has one ("Waiting for the lake writer"). No bar. | Cancel (queued jobs can always be cancelled) | First running event replaces it. | Minor |
| Indeterminate step | Steps with no total | Hatched bar segment, no count, no step ETA. | none | Overall bar still moves from finished siblings. | Minor |
| No tree | Old jobs, legacy handlers | Today's bar and message. "Show all steps" hidden. | Same as today | none | Minor |
| Pruned finished units | Long steps | "and {n} earlier {units}" row under the kept children | none | none | Cosmetic |
| ETA not yet known | First minute, early fraction | No ETA text at all (no "calculating") | none | Appears when the rules in 2.3 hold. | Cosmetic |
| Trials, none yet | Lab run page, tuning started | "No trial has finished yet. The first one usually takes the longest." | none | First finished trial fills the table. | Minor |
| Trials, read failed | Lab run page | Inline error with Try again (shared error state) | Try again | Next tuning change retries. | Minor |
| Failed | Any job | Outcome line, failed step open in loss tone, job error under it, admin detail as today | Run again from the page | none | Major |

## 8. Edge case catalog

| Scenario | Design now | Change | Severity |
|---|---|---|---|
| Trial 0 is slow, trials 1 to 19 finish | Hidden: ordered `on_result` | Done callbacks count completions out of order (section 3, point 5). | Critical |
| A unit takes 40 min (a 729-ticker trial) | Bar sits still | Worker reports the trial's days or ticker batches; the stall rule uses that unit's own pace. | Critical |
| A survival test re-tunes (walk-forward, MCPT) | Nothing | The re-tuning trials report under that test's fold, not under the top-level Tuning step: `trial_sink` is cleared inside trials and the ambient step is the test's. | Major |
| Two tabs follow the same job | Two streams | Fine: reads only. | Minor |
| Job with 10,000 tasks (`run_tasks` over dates) | n/a | One step with a count; no per-task nodes unless a task reports something inside itself; pruning keeps the tree small. | Major |
| Worker crashes mid-task | Pool raises | The task's node is marked `failed` by the parent when its future raises; the job fails as today. | Major |
| Clock skew between server and browser | n/a | The client computes "ago" against the server time sent with each event (`server_time` on `JobEvent` and `Job`), not the browser clock. | Major |
| Progress write hits `database is locked` | n/a | Writer skips this tick and retries; never blocks the handler. | Major |
| A handler calls legacy `ctx.progress` and steps | n/a | Floor rule (2.2 point 5). The floor never pulls the bar backwards. | Minor |
| Fraction goes backwards (a later plan adds work) | n/a | The overall percent never decreases while running: the server (2.2 point 6) and the console both hold the highest value seen, and the server caps leaf fractions at 0.99. | Minor |
| Remote worker loses its lease | Job requeued | `progress_json` is cleared with `progress`; the console shows queued again. | Minor |

## 9. Copy deck

Sentence case, no em dashes, figures in mono. Composition is done in one helper (`shared/progress-words.ts`) so phrasing stays consistent.

| Place | String |
|---|---|
| Overall line | "{percent}" then "about {eta} left" when shown. Rough basis adds nothing; the word "about" carries it. |
| Step line, counted | "{Label}: {done} of {total} {unit plural}" ("Tuning: 7 of 20 trials") |
| Step line, running child | "{Label} {i} of {total}" ("Permutation 140 of 1,000") |
| Step line, indeterminate | "{Label}" plus "{detail}" when present ("Fetching missing data, AAPL.US") |
| Step ETA | "about {eta} left in this step" |
| Updated | "Updated {n} s ago", "Updated {n} min ago" |
| Queued | "Waiting for a worker", "Waiting for the lake writer", "Waiting for the tick lane" |
| Stalled | "Nothing has moved for {n} min. {Unit} {i} is still running." |
| Stalled (server mark) | "Stalled for {n} min in {step}. Cancel it, or run it again." |
| Process gone | "No word from this job for {n} min. The server may have restarted." |
| Stream lost | "Lost contact with the server. Retrying." |
| Cancel button | "Stop this run" (lab), "Cancel job" (others) |
| Cancel requested | "Stopping after the current step." |
| Not cancellable | "This job cannot be stopped part way." |
| Disclosure | "Show all steps", "Hide steps" |
| Finished, tree title | "Where the time went" |
| Pruned row | "and {n} earlier {unit plural}" |
| Trials empty | "No trial has finished yet. The first one usually takes the longest." |
| Announcement | "{Label}. {step line}" ("Robustness tests. Permutation test, 140 of 1,000 permutations") |
| Status words for the tree | done "Done", running "Running", pending "Waiting", failed "Failed", cancelled "Stopped", skipped "Skipped" |

## 10. Build lanes

Three lanes with disjoint files. The contract between them is sections 2.1, 2.8, 3 (message shape) and 5. Each lane works test first (CLAUDE.md TDD rule) and stays hermetic.

### Lane A: backend core

Owns: `src/stonks/core/progress.py` (new), `src/stonks/app/jobs.py`, `src/stonks/store/migrations_sqlite/064_job_progress.sql` (new), `src/stonks/lab/trials.py`, `src/stonks/api/routers/jobs.py`, `src/stonks/api/routers/lab.py` (trials route only), `src/stonks/app/lab_trials.py` (new service for the trials read), `src/stonks/app/lab_workers.py`, `src/stonks/api/routers/lab_worker.py`, `src/stonks/lab/offload/queue.py`, `src/stonks/lab/offload/remote_worker.py`, `src/stonks/lab/offload/api_client.py`, `src/stonks/api/openapi.py` output (`web/openapi.json`, `docs/api/*`, `docs/mcp.md`), tests under `tests/unit/test_progress*.py`, `tests/unit/test_jobs*.py`, `tests/integration/api/test_jobs*`.

Delivers: the tree, roll-up, ETA, pruning, freeze, ambient API, `WorkerMessage` encode and apply; `ProgressWriter` thread; `Job` fields; SSE payload; trials route; heartbeat tree; migration; regenerated contract.

### Lane B: job reporters

Owns: `src/stonks/lab/parallel.py`, `src/stonks/lab/tuning/*`, `src/stonks/lab/runner.py`, `src/stonks/lab/survival/*`, `src/stonks/lab/heatmap.py`, `src/stonks/lab/signal_eval.py`, `src/stonks/backtest/engine.py`, `src/stonks/app/lab.py`, `src/stonks/app/sweep.py`, `src/stonks/app/studio.py`, `src/stonks/app/universes.py`, `src/stonks/ingest/ensure.py`, `src/stonks/ingest/pipeline.py`, `src/stonks/app/ingest.py`, `src/stonks/app/factors.py`, `src/stonks/app/signals.py`, `src/stonks/app/screener.py`, `src/stonks/app/options.py`, `src/stonks/app/lab_verify.py`, `src/stonks/app/model_versions.py`, `src/stonks/lifecycle/retrain.py`, `src/stonks/app/assistant_research.py`, `src/stonks/app/ticks.py`, `src/stonks/app/backups.py`, `src/stonks/app/calendars.py`, `src/stonks/app/backfill_topup.py`, `src/stonks/app/backfill_job.py`, and their tests.

Delivers: the worker queue bridge and done-callback counting in `run_tasks`; steps and weights from section 4; `progress_weight` on survival tests; `LabRunner(job_id=...)`; ensure mirroring; backfill tracker on `BackfillStatusView`. Until lane A lands, it codes against the section 2.8 signatures.

### Lane C: console

Owns: `web/src/app/shared/ui/live-progress.ts` (new), `web/src/app/shared/ui/job-progress.ts` (becomes a wrapper over it, same selector and inputs), `web/src/app/shared/progress-words.ts` (new), `web/src/app/core/jobs/*`, `web/src/app/api/jobs-api.service.ts`, `web/src/app/api/lab*.service.ts` (trials read), `web/src/app/api/generated/*` (`npm run api:generate`), `web/src/app/pages/lab/*` (lab page job block and trials table), `web/src/app/pages/ops/jobs.page.ts` (new) and `ops.routes.ts`, `web/src/app/shell/nav-items.ts` (Jobs entry), `web/src/app/pages/data/backfill.page.ts`, `web/src/app/pages/universes/universe-detail.page.ts`, `tests/e2e/*` for progress, and specs.

Delivers: the component per sections 6, 7 and 9; `JobHandle` gains `tree`, `steps`, `eta`, `updatedAt`, `aliveAt`, `cancellable`; every page using `<app-job-progress>` gets the upgrade through the wrapper; headless Playwright screenshots on desktop and a 390 px phone, light and dark, reduced motion on.

### Test plan

- Unit: roll-up with weights, planned and pruned children; ETA rules; floor rule; freeze per terminal status; size cap; no-op without a tracker; writer throttle with a fake clock (at most 1 write per second by default, beat every 15 s); worker messages applied out of order.
- Unit: `run_tasks` counts out of order with a fake slow task 0; serial path advances; nested worker steps graft under `task-{i}`.
- Integration: a lab run on `FakeDataSource` with 4 trials and 2 survival tests produces the stage tree, a moving fraction, `lab_runs.job_id`, and live trials from the new route; SSE carries the tree; a cancelled run freezes as `cancelled`.
- Console: component states from section 7 in specs; e2e on the seeded stack (`tests/e2e/stack.py`) following a lab run to completion.

## 11. Decisions

The owner answered the two open questions of the first draft.

- **The shell shows running jobs: yes.** The top bar (desktop and phone) carries a running-jobs indicator, hidden while nothing runs. It shows the count and opens, on hover or a click or tap, a short list: the job's kind, its step line, percent and time left. A row opens the job's page: `/lab?job={id}` for lab runs, backtests, sweeps and signal checks, `/ops/jobs?job={id}` (the row opens in place) for everything else, and "All jobs" opens the Jobs page. One quiet poll feeds it (`core/jobs/running-jobs.service.ts`): every 5 s while a job runs, every 20 s otherwise, paused while the tab is hidden, each read cut off after 8 s, no error toasts, hidden after three failed reads in a row. The API scopes the list, so a viewer sees only their own jobs. A polite live region says when a job starts or ends, never the percent.
- **The lab page keeps the full tree closed: no.** The lab page shows only the active path like every other page. "Show all steps" starts closed everywhere; only a failed job opens its tree, at the failed step.
