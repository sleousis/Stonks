import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import { getAppLogs } from './generated/sdk/operations.gen';
import type { AppLogLine } from './models';

export type AppLogLevel = AppLogLine['level'];

/**
 * The app's own last log lines for admins (docs/operations.md, "Reading the
 * log"), newest first and redacted by the server. The page shows a failed
 * read itself, so it never toasts.
 */
@Injectable({ providedIn: 'root' })
export class AppLogsService {
  /** Lines at `level` or above, of one run, tick, job or request if given. */
  read(level: AppLogLevel | null, runId: string, limit = 500) {
    return unwrap(
      getAppLogs({
        query: { limit, ...(level ? { level } : {}), ...(runId ? { run_id: runId } : {}) },
        headers: SILENT_HEADERS,
      }),
    );
  }
}
