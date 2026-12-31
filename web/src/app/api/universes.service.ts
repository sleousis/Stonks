import { Injectable } from '@angular/core';

import { allItems, unwrap } from './api-call';
import {
  addSymbolChange,
  createUniverse,
  deleteUniverse,
  ensureUniverseData,
  getUniverse,
  getUniverseCoverage,
  getUniverseEnsureResult,
  getUniverseHistory,
  getUniverseMembers,
  getUniverseRefreshResult,
  importIndexHistory,
  listUniverseExchanges,
  listSymbolChanges,
  listUniverses,
  refreshUniverse,
  removeSymbolChange,
  shareUniverse,
  updateUniverse,
} from './generated/sdk/universes.gen';
import type {
  EnsureDataRequest,
  IndexHistoryImport,
  SymbolChangeCreate,
  SymbolChangeDelete,
  UniverseCreate,
  UniverseUpdate,
} from './models';

/** One page of membership history, narrowed to tickers containing `ticker`. */
export interface HistoryQuery {
  ticker?: string | null;
  limit?: number;
  offset?: number;
}

/** Stored universes, their point-in-time members, and refresh / ensure-data jobs. */
@Injectable({ providedIn: 'root' })
export class UniversesService {
  list() {
    return allItems((query) => unwrap(listUniverses({ query })));
  }

  get(id: string) {
    return unwrap(getUniverse({ path: { universe_id: id } }));
  }

  create(body: UniverseCreate) {
    return unwrap(createUniverse({ body }));
  }

  /** Replace the definition. The members stay until the next refresh. */
  update(id: string, body: UniverseUpdate) {
    return unwrap(updateUniverse({ path: { universe_id: id }, body }));
  }

  /** Membership spans, latest change first. */
  history(id: string, q: HistoryQuery = {}) {
    return unwrap(
      getUniverseHistory({
        path: { universe_id: id },
        query: { ticker: q.ticker || null, limit: q.limit, offset: q.offset },
      }),
    );
  }

  /** Exchanges our instruments name, for the exchange picker. */
  exchanges() {
    return allItems((query) => unwrap(listUniverseExchanges({ query })));
  }

  /** 409 `universe_in_use` with `used_by` while something names it. */
  delete(id: string) {
    return unwrap(deleteUniverse({ path: { universe_id: id } }));
  }

  /** Members on `asOf` (today when omitted). */
  members(id: string, asOf?: string | null) {
    return unwrap(
      getUniverseMembers({ path: { universe_id: id }, query: { as_of: asOf || null } }),
    );
  }

  /** Members per year against today's count, warned when the history thins out. */
  coverage(id: string) {
    return unwrap(getUniverseCoverage({ path: { universe_id: id } }));
  }

  importIndexHistory(body: IndexHistoryImport) {
    return unwrap(importIndexHistory({ body }));
  }

  /** Symbol change rows (admins): stored ones first, then the bundled seed. */
  symbolChanges() {
    return allItems((query) => unwrap(listSymbolChanges({ query })));
  }

  addSymbolChange(body: SymbolChangeCreate) {
    return unwrap(addSymbolChange({ body }));
  }

  removeSymbolChange(body: SymbolChangeDelete) {
    return unwrap(removeSymbolChange({ body }));
  }

  /** Starts a background job; follow it, then read `refreshResult`. */
  refresh(id: string) {
    return unwrap(refreshUniverse({ path: { universe_id: id } }));
  }

  refreshResult(jobId: string) {
    return unwrap(getUniverseRefreshResult({ path: { job_id: jobId } }));
  }

  /** Fetches only the missing bars for the members over a window (a background job). */
  ensure(id: string, body: EnsureDataRequest) {
    return unwrap(ensureUniverseData({ path: { universe_id: id }, body }));
  }

  ensureResult(jobId: string) {
    return unwrap(getUniverseEnsureResult({ path: { job_id: jobId } }));
  }

  /** The one "shared with everyone" switch (REQ-UNIV-SET-23). */
  share(id: string, shared: boolean) {
    return unwrap(shareUniverse({ path: { universe_id: id }, body: { shared } }));
  }
}
