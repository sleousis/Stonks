import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  arrangeDeputyPractice,
  callOffDeputyPractice,
  finishDeputyPractice,
  getDeputyPractice,
  listDeputyPractices,
  startDeputyPractice,
  stopDeputyPractice,
} from './generated/sdk/halts.gen';

/**
 * The deputy's yearly practice stop (REQ-OPS-ABS-6). An admin arranges it on
 * a paper portfolio, the deputy stops that one and says what was unclear.
 */
@Injectable({ providedIn: 'root' })
export class DeputyPracticeService {
  /** For the deputy: whether a practice waits. Silent, the stop button matters more. */
  current() {
    return unwrap(getDeputyPractice({ headers: SILENT_HEADERS }));
  }

  start() {
    return unwrap(startDeputyPractice());
  }

  /** Stop the practice's paper portfolio, and no other. */
  stop() {
    return unwrap(stopDeputyPractice());
  }

  finish(unclear: string) {
    return unwrap(finishDeputyPractice({ body: { unclear } }));
  }

  /** For admins: every practice, newest first. */
  history() {
    return unwrap(listDeputyPractices());
  }

  arrange(portfolioId: string) {
    return unwrap(arrangeDeputyPractice({ body: { portfolio_id: portfolioId } }));
  }

  callOff() {
    return unwrap(callOffDeputyPractice());
  }
}
