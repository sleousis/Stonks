import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import { getPlatform, getPlatformHistory, getPlatformLogs } from './generated/sdk/platform.gen';

/** Which lines of a native log file: all, or errors or warnings only. */
export type PlatformLogLevel = 'error' | 'warning' | null;

/**
 * The platform monitor's detail for admins (System > Platform,
 * docs/monitoring.md): host, GPU, containers, log counts and sparklines,
 * a metric's history and a redacted log tail. Read only. The overview
 * answers even with no monitor (`reachable: false`), so it never toasts.
 */
@Injectable({ providedIn: 'root' })
export class PlatformService {
  overview() {
    return unwrap(getPlatform({ headers: SILENT_HEADERS }));
  }

  history(key: string, hours = 24) {
    return unwrap(getPlatformHistory({ query: { key, hours } }));
  }

  logs(file: string, level: PlatformLogLevel = null, limit = 200) {
    return unwrap(
      getPlatformLogs({
        query: { file, limit, ...(level ? { level } : {}) },
        headers: SILENT_HEADERS,
      }),
    );
  }
}
