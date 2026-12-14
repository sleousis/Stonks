import { Injectable } from '@angular/core';

import { unwrap } from './api-call';
import {
  cancelIngest,
  getBackfillStatus,
  getIngestResult,
  listBackfillFailedUnits,
  listDataSources,
  listIngestRuns,
  pauseBackfill,
  resumeBackfill,
  retryBackfill,
  startIngest,
} from './generated/sdk.gen';
import type { IngestRequest, ListBackfillFailedUnitsData, ListIngestRunsData } from './models';

/**
 * Ingest runs, data sources, triggering an ingest (a background job), and
 * the full backfill that runs inside the app (docs/backfill.md).
 */
@Injectable({ providedIn: 'root' })
export class IngestService {
  runs(query?: ListIngestRunsData['query']) {
    return unwrap(listIngestRuns({ query }));
  }

  start(body: IngestRequest) {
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

  /** Give the failed parts of these phases new attempts. */
  retryBackfill(reason: string, phases: string[]) {
    return unwrap(retryBackfill({ body: { reason, phases } }));
  }
}
