import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  cancelIngest,
  drawFilingReview,
  getBackfillStatus,
  getFilingReview,
  getIngestResult,
  listBackfillFailedUnits,
  listIngestRuns,
  pauseBackfill,
  readFilingFigure,
  resumeBackfill,
  retryBackfill,
  startIngest,
} from './generated/sdk/ingest.gen';
import { listDataSources } from './generated/sdk/sources.gen';
import type { IngestStart, ListBackfillFailedUnitsData, ListIngestRunsData } from './models';

/**
 * Ingest runs, data sources, triggering an ingest (a background job), and
 * the full backfill that runs inside the app (docs/backfill.md).
 */
@Injectable({ providedIn: 'root' })
export class IngestService {
  runs(query?: ListIngestRunsData['query']) {
    return unwrap(listIngestRuns({ query }));
  }

  start(body: IngestStart) {
    return unwrap(startIngest({ body }));
  }

  /** Cancel an update: a queued one never runs, a running one stops after the ticker in flight. */
  cancel(jobId: string) {
    return unwrap(cancelIngest({ path: { job_id: jobId } }));
  }

  result(jobId: string) {
    return unwrap(getIngestResult({ path: { job_id: jobId } }));
  }

  sources() {
    return unwrap(listDataSources());
  }

  /** The same list for the footer's data credit: a failed read never toasts. */
  sourcesQuietly() {
    return unwrap(listDataSources({ headers: SILENT_HEADERS }));
  }

  /** Per phase progress, calls today against the budget, running or paused. */
  backfillStatus() {
    return unwrap(getBackfillStatus());
  }

  /** Pause once the batch in flight is stored. The reason goes in the audit log. */
  pauseBackfill(reason: string) {
    return unwrap(pauseBackfill({ body: { reason } }));
  }

  /** Resume with the phases it was started with. */
  resumeBackfill(reason: string) {
    return unwrap(resumeBackfill({ body: { reason } }));
  }

  /** The parts given up on, each with its last error. */
  failedBackfillUnits(query?: ListBackfillFailedUnitsData['query']) {
    return unwrap(listBackfillFailedUnits({ query }));
  }

  /** The filings a person checks by hand, the score and the vendor's share. */
  filingReview() {
    return unwrap(getFilingReview());
  }

  /** Draw 30 filings. `replace` gives up the readings of the last draw. */
  drawFilingReview(replace: boolean) {
    return unwrap(drawFilingReview({ body: { replace } }));
  }

  /** Keep the full amount a person read in the filing for one figure. */
  readFilingFigure(figureId: number, value: number) {
    return unwrap(readFilingFigure({ path: { figure_id: figureId }, body: { reading: value } }));
  }

  /** Give the failed parts of these phases new attempts. */
  retryBackfill(reason: string, phases: string[]) {
    return unwrap(retryBackfill({ body: { reason, phases } }));
  }
}
