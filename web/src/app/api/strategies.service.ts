import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { allItems, unwrap } from './api-call';
import {
  getGoLiveReport,
  getLeaderboard,
  getStrategy,
  getStrategyHistory,
  getStrategyLibrary,
  getStrategySummary,
  getStrategyVersionLinks,
  getTearSheet,
  linkOlderVersion,
  listStrategies,
  markStrategyReviewed,
  promoteStrategy,
  reportStrategy,
  retireStrategy,
  shadowStrategy,
  unlinkOlderVersion,
} from './generated/sdk.gen';
import type {
  GetLeaderboardData,
  ListStrategiesData,
  StatusChangeRequest,
  StrategyStatus,
} from './models';

/** Registered strategies, their survival reports, and status changes. */
@Injectable({ providedIn: 'root' })
export class StrategiesService {
  list(query?: ListStrategiesData['query']) {
    return unwrap(listStrategies({ query }));
  }

  /** Number of strategies with a status (one row fetched, `total` read). */
  async count(status: StrategyStatus): Promise<number> {
    const page = await this.list({ status, limit: 1 });
    return page.total;
  }

  /** How many strategies are active, in shadow and retired, in one call. */
  summary() {
    return unwrap(getStrategySummary());
  }

  get(strategyId: string) {
    return unwrap(getStrategy({ path: { strategy_id: strategyId } }));
  }

  /** The go-live gate's checks of the strategy's paper period (reports only). */
  golive(strategyId: string, since?: string) {
    return unwrap(
      getGoLiveReport({ path: { strategy_id: strategyId }, query: since ? { since } : undefined }),
    );
  }

  /** Every strategy put on trial here and the built-in ideas, by evidence level. */
  library() {
    return unwrap(getStrategyLibrary());
  }

  /** Every strategy ranked by its verdict. */
  leaderboard(query?: GetLeaderboardData['query']) {
    return unwrap(getLeaderboard({ query }));
  }

  /** One strategy on one page, from stored results. */
  tearSheet(strategyId: string) {
    return unwrap(getTearSheet({ path: { strategy_id: strategyId } }));
  }

  /** Audited status changes and interventions, oldest first. */
  history(strategyId: string) {
    return allItems((query) =>
      unwrap(getStrategyHistory({ path: { strategy_id: strategyId }, query })),
    );
  }

  /**
   * Move to active. The API answers 409 when the go-live gate refuses; send
   * `override` with a reason of at least 20 characters to promote anyway.
   * `silent` skips the error toast (the caller handles the 409 itself).
   */
  promote(strategyId: string, body: StatusChangeRequest, silent = false) {
    return unwrap(
      promoteStrategy({
        path: { strategy_id: strategyId },
        body,
        headers: silent ? SILENT_HEADERS : undefined,
      }),
    );
  }

  /** Move to shadow; `reason` is required. */
  shadow(strategyId: string, body: StatusChangeRequest) {
    return unwrap(shadowStrategy({ path: { strategy_id: strategyId }, body }));
  }

  /** Move to retired; `reason` is required. */
  retire(strategyId: string, body: StatusChangeRequest) {
    return unwrap(retireStrategy({ path: { strategy_id: strategyId }, body }));
  }

  /** What it is a newer version of, and its own newest version (REQ-LEAD-LIB-7). */
  versionLinks(strategyId: string) {
    const path = { strategy_id: strategyId };
    return unwrap(getStrategyVersionLinks({ path, headers: SILENT_HEADERS }));
  }

  /** Say it is a newer version of `older`: the followers of that one are told once. */
  linkOlderVersion(strategyId: string, older: string) {
    const path = { strategy_id: strategyId };
    return unwrap(linkOlderVersion({ path, body: { strategy_id: older } }));
  }

  unlinkOlderVersion(strategyId: string) {
    return unwrap(unlinkOlderVersion({ path: { strategy_id: strategyId } }));
  }

  /** Record the author's or an admin's periodic review of an approved strategy (REQ-STRAT-MON-4). */
  markReviewed(strategyId: string, notes = '') {
    return unwrap(markStrategyReviewed({ path: { strategy_id: strategyId }, body: { notes } }));
  }

  /** Tell the admins a shared strategy is abusive or misleading (REQ-STRAT-SEC-10). */
  report(strategyId: string, reason: string) {
    return unwrap(reportStrategy({ path: { strategy_id: strategyId }, body: { reason } }));
  }
}
