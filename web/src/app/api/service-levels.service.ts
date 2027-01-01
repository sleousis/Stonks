import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import { getServiceLevels } from './generated/sdk/status.gen';

/** The written service levels, their 28-day result and error budget (docs/slo.md). */
@Injectable({ providedIn: 'root' })
export class ServiceLevelsService {
  board() {
    return unwrap(getServiceLevels({ headers: SILENT_HEADERS }));
  }
}
