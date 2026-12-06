import { Injectable } from '@angular/core';

import { unwrap } from './api-call';
import {
  getBacktestResult,
  getLabEnsureResult,
  getLabRunResult,
  getLabRunTrials,
  getLedgerRun,
  getSweepResult,
  listCostModels,
  listLabObjectives,
  listLabTuners,
  listLedgerRuns,
  listSurvivalPresets,
  listSurvivalTests,
  startBacktest,
  startLabRun,
  startSweep,
} from './generated/sdk.gen';
import type {
  BacktestRequest,
  LabRunRequest,
  LabRunTrials,
  LabTrialView,
  ListLedgerRunsData,
  SweepRequest,
} from './models';

/** The trials a lab run recorded so far, always with a list (`GET /api/lab/runs/{job_id}/trials`). */
export type LabRunTrialsView = LabRunTrials & { trials: LabTrialView[] };
export type { LabTrialView };

/**
 * Backtests, lab runs and sweeps (background jobs), their results, the test
 * catalog and presets, and the trial ledger.
 */
@Injectable({ providedIn: 'root' })
export class LabService {
  startBacktest(body: BacktestRequest) {
    return unwrap(startBacktest({ body }));
  }

  backtestResult(jobId: string) {
    return unwrap(getBacktestResult({ path: { job_id: jobId } }));
  }

  startLabRun(body: LabRunRequest) {
    return unwrap(startLabRun({ body }));
  }

  labRunResult(jobId: string) {
    return unwrap(getLabRunResult({ path: { job_id: jobId } }));
  }

  /** The trials a lab run job finished so far, in trial order; read while it runs. */
  async labRunTrials(jobId: string): Promise<LabRunTrialsView> {
    const view = await unwrap(getLabRunTrials({ path: { job_id: jobId } }));
    return { ...view, trials: view.trials ?? [] };
  }

  /** The report of a lab run's data job (its `ensure_job_id`): what it fetched. */
  ensureResult(jobId: string) {
    return unwrap(getLabEnsureResult({ path: { job_id: jobId } }));
  }

  startSweep(body: SweepRequest) {
    return unwrap(startSweep({ body }));
  }

  sweepResult(jobId: string) {
    return unwrap(getSweepResult({ path: { job_id: jobId } }));
  }

  /** Every survival test with the JSON Schema of its options. */
  survivalTests() {
    return unwrap(listSurvivalTests());
  }

  /** The named suites (quick, standard, promotion) and the tests in each. */
  survivalPresets() {
    return unwrap(listSurvivalPresets());
  }

  /** Every objective a lab run can name, with its label (the API's registry). */
  objectives() {
    return unwrap(listLabObjectives());
  }

  /** Every tuner a lab run can name, with its label and options schema. */
  tuners() {
    return unwrap(listLabTuners());
  }

  costModels() {
    return unwrap(listCostModels());
  }

  /** Recorded lab runs, newest first (one page; filter by strategy class). */
  ledgerRuns(query?: ListLedgerRunsData['query']) {
    return unwrap(listLedgerRuns({ query }));
  }

  /** One recorded lab run with every trial and its class's trial count. */
  ledgerRun(runId: string) {
    return unwrap(getLedgerRun({ path: { run_id: runId } }));
  }
}
