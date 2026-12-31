import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  getBacktestResult,
  getLabEnsureResult,
  getLabLockbox,
  getLabRunPartial,
  getLabRunResult,
  getLabRunTrials,
  getLabVerifyResult,
  getLedgerRun,
  getSweepResult,
  listCostModels,
  listCryptoExchangeFees,
  listLabForecasters,
  listLabObjectives,
  listLabTuners,
  listLabVerifyChecks,
  listLedgerRuns,
  listSurvivalPresets,
  listSurvivalTests,
  registerLabRun,
  startBacktest,
  startLabRun,
  startLabVerify,
  startSweep,
} from './generated/sdk.gen';
import type {
  BacktestRequest,
  LabRunRequest,
  LabRunTrials,
  LabTrialView,
  ListLedgerRunsData,
  SweepRequest,
  VerifyRequest,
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

  /**
   * The lockbox (REQ-LAB-DATA-12): its length, first day and openings. Read
   * in the background (no toast): the forms fall back to the default 12 months.
   */
  lockbox() {
    return unwrap(getLabLockbox({ headers: SILENT_HEADERS }));
  }

  /** `silent` skips the error toast: the caller shows a lockbox refusal by the window. */
  startLabRun(body: LabRunRequest, silent = false) {
    return unwrap(startLabRun({ body, headers: silent ? SILENT_HEADERS : undefined }));
  }

  labRunResult(jobId: string) {
    return unwrap(getLabRunResult({ path: { job_id: jobId } }));
  }

  /** What a stopped lab run had finished: its stages and trials, never a verdict. */
  labRunPartial(jobId: string) {
    return unwrap(getLabRunPartial({ path: { job_id: jobId } }));
  }

  /** Put the strategy of a finished, passing run on trial, with no new run. */
  registerLabRun(jobId: string) {
    return unwrap(registerLabRun({ path: { job_id: jobId } }));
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

  /** `silent` skips the error toast: the caller shows a lockbox refusal by the window. */
  startSweep(body: SweepRequest, silent = false) {
    return unwrap(startSweep({ body, headers: silent ? SILENT_HEADERS : undefined }));
  }

  /** A sweep's rows; a cancelled one keeps the rows that finished. */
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

  /** Every forecasting model a lab run can name, and whether it runs on this server. */
  forecasters() {
    return unwrap(listLabForecasters());
  }

  /** Every crypto exchange a test can name, with its fees. */
  cryptoExchanges() {
    return unwrap(listCryptoExchangeFees({ headers: SILENT_HEADERS }));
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

  /** Queue a rerun of lab runs or strategies from their stored manifests. */
  startVerify(body: VerifyRequest) {
    return unwrap(startLabVerify({ body }));
  }

  /** A succeeded verify job's reports. */
  verifyResult(jobId: string) {
    return unwrap(getLabVerifyResult({ path: { job_id: jobId } }));
  }

  /** Stored verify checks, newest first, of one run or strategy when given. */
  verifyChecks(target?: string | null, limit = 20) {
    return unwrap(listLabVerifyChecks({ query: { target: target || undefined, limit } }));
  }
}
