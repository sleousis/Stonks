import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import { listJobs } from './generated/sdk/jobs.gen';
import { listInstruments } from './generated/sdk/market.gen';
import { listStrategies } from './generated/sdk/strategies.gen';
import type { ListInstrumentsData } from './models';

/** The asset classes an instrument search can be narrowed to. */
export type InstrumentAssetClass = NonNullable<
  NonNullable<ListInstrumentsData['query']>['asset_class']
>;

/**
 * Background reads for the command palette. They run as the trader types,
 * so failures are silent (no error toast): the palette shows its own
 * "could not search" line instead.
 */
@Injectable({ providedIn: 'root' })
export class SearchService {
  /** Registered strategies (every status), for client-side matching. */
  strategies(limit = 200) {
    return unwrap(listStrategies({ query: { limit }, headers: SILENT_HEADERS }));
  }

  /**
   * Instruments matching `q`, best first: the exact id, then the code before
   * the dot ("aapl" finds AAPL.US), then id and name prefixes, then any
   * substring; listed before delisted. `assetClass` narrows the search.
   */
  instruments(q: string, limit = 8, assetClass?: InstrumentAssetClass | null) {
    const query: NonNullable<ListInstrumentsData['query']> = { q, limit };
    if (assetClass) query.asset_class = assetClass;
    return unwrap(listInstruments({ query, headers: SILENT_HEADERS }));
  }

  /** Most recent background jobs (ticks, backtests, lab runs, ingests). */
  recentJobs(limit = 8) {
    return unwrap(listJobs({ query: { limit }, headers: SILENT_HEADERS }));
  }
}
