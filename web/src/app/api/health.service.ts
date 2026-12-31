import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  getHealth,
  getHealthReport,
  getPriceCheck,
  runHealthChecks,
} from './generated/sdk/health.gen';
import { getStatusOutages, getStatusPage } from './generated/sdk/status.gen';
import type { GetHealthReportData } from './models';

/** Liveness (version) and the operational health report (freshness, ticks, …). */
@Injectable({ providedIn: 'root' })
export class HealthService {
  ping() {
    return unwrap(getHealth());
  }

  report(query?: GetHealthReportData['query']) {
    return unwrap(getHealthReport({ query }));
  }

  /** Where the public status page is (`[status_board] page_url`), or a null url. */
  statusPage() {
    return unwrap(getStatusPage());
  }

  /** What is down now and since when (REQ-UX-RESIL-8). Quiet: a background read. */
  outages() {
    return unwrap(getStatusOutages({ headers: SILENT_HEADERS }));
  }

  /** The newest second-source price check, or null before the first (roadmap 23.6). */
  priceCheck() {
    return unwrap(getPriceCheck());
  }

  /**
   * Run every check now, like the scheduled health job: it opens the
   * operational halt on stale data or a stuck run and clears it once the
   * checks pass. Admins only.
   */
  runChecks(tickers?: string[]) {
    return unwrap(runHealthChecks({ body: { tickers: tickers?.length ? tickers : null } }));
  }
}
