import { Injectable, inject } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  getRawTrades,
  getRawTradesResult,
  getSecondBars,
  planRawTrades,
  startRawTradesFetch,
} from './generated/sdk/raw-trades.gen';
import { JobsApiService } from './jobs-api.service';
import type { RawTradesRange } from './models';

/**
 * The store of raw trades and quotes (docs/raw-trades.md): what it holds,
 * what fetching past trades takes, the fetch (a background job), and bars
 * of seconds built from a stored day.
 */
@Injectable({ providedIn: 'root' })
export class RawTradesService {
  private readonly jobs = inject(JobsApiService);

  view() {
    return unwrap(getRawTrades());
  }

  /** A read sent as a POST; silent, because the panel shows its own error. */
  plan(body: RawTradesRange) {
    return unwrap(planRawTrades({ body, headers: SILENT_HEADERS }));
  }

  fetch(body: RawTradesRange) {
    return unwrap(startRawTradesFetch({ body }));
  }

  result(jobId: string) {
    return unwrap(getRawTradesResult({ path: { job_id: jobId } }));
  }

  /** Stops after the request in flight. The days already stored stay. */
  cancel(jobId: string) {
    return this.jobs.cancel(jobId);
  }

  /** At most an hour of 1 second bars; `after` reads on from there. */
  bars(ticker: string, day: string, seconds: number, after?: string | null) {
    return unwrap(
      getSecondBars({ path: { ticker }, query: { day, seconds, after: after || undefined } }),
    );
  }
}
