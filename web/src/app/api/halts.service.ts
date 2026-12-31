import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { allItems, unwrap } from './api-call';
import {
  clearHalt,
  engageKillSwitch,
  getHalt,
  getResumeChecks,
  listHalts,
  listStrategyStops,
  resumeKillSwitch,
  resumeStrategy,
  stopStrategy,
} from './generated/sdk/halts.gen';
import type {
  ClearHaltRequest,
  KillSwitchRequest,
  ResumeRequest,
  StrategyStopRequest,
} from './models';

/** The exact text `POST /api/halts/{id}/resume` needs. */
export const RESUME_CONFIRMATION = 'RESUME TRADING';

/** Trading halts: the kill switch, circuit-breaker trips and the operational halt. */
@Injectable({ providedIn: 'root' })
export class HaltsService {
  /** Active halts, or every halt with `includeCleared`. `silent` skips error toasts (polling). */
  list(includeCleared = false, silent = false) {
    return allItems((page) =>
      unwrap(
        listHalts({
          query: { include_cleared: includeCleared, ...page },
          headers: silent ? SILENT_HEADERS : undefined,
        }),
      ),
    );
  }

  get(id: number) {
    return unwrap(getHalt({ path: { halt_id: id } }));
  }

  kill(body: KillSwitchRequest) {
    return unwrap(engageKillSwitch({ body }));
  }

  /** What a resume checks first (gateway, last reconcile, account, equity cover). Read only. */
  resumeChecks(id: number) {
    return unwrap(getResumeChecks({ path: { halt_id: id }, headers: SILENT_HEADERS }));
  }

  /**
   * Real money (`real_money` on the halt) needs a fresh second factor and
   * `confirmation` = `RESUME TRADING`; a paper-only resume needs the reason only.
   */
  resume(id: number, body: ResumeRequest) {
    return unwrap(resumeKillSwitch({ path: { halt_id: id }, body }));
  }

  /** Clear a circuit-breaker or operational halt. Real money needs a fresh second factor. */
  clear(id: number, body: ClearHaltRequest) {
    return unwrap(clearHalt({ path: { halt_id: id }, body }));
  }

  /** Your strategy stops: open ones, or every one with `includeCleared`. */
  strategyStops(includeCleared = false, silent = false) {
    return allItems((page) =>
      unwrap(
        listStrategyStops({
          query: { include_cleared: includeCleared, ...page },
          headers: silent ? SILENT_HEADERS : undefined,
        }),
      ),
    );
  }

  /** Stop one strategy in one portfolio of yours, or every one that follows it. */
  stopStrategy(body: StrategyStopRequest) {
    return unwrap(stopStrategy({ body }));
  }

  /** Let it open orders again there. Real money needs a fresh second factor. */
  resumeStrategy(id: number, body: ClearHaltRequest) {
    return unwrap(resumeStrategy({ path: { stop_id: id }, body }));
  }
}
