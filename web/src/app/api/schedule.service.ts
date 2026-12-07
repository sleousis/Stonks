import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import { getMarketHours, getSchedule, runScheduledJobNow } from './generated/sdk.gen';
import type { GetScheduleData, RunNowRequest } from './models';

/** The scheduler: jobs with their next run, recent runs, and run-now. */
@Injectable({ providedIn: 'root' })
export class ScheduleService {
  /** `silent` skips the error toast (background reads such as the session strip). */
  overview(query?: GetScheduleData['query'], silent = false) {
    return unwrap(getSchedule({ query, headers: silent ? SILENT_HEADERS : undefined }));
  }

  /**
   * Today's and the next US market session from the exchange calendar.
   * Public (the signed-out landing page reads it) and silent: a failure
   * leaves the caller's regular hours in place.
   */
  marketHours() {
    return unwrap(getMarketHours({ headers: SILENT_HEADERS }));
  }

  /** Starts in the background; the run shows up in `overview()`. */
  runNow(job: string, body: RunNowRequest = {}) {
    return unwrap(runScheduledJobNow({ path: { job }, body }));
  }
}
