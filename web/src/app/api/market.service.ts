import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { t } from '../core/i18n/translate';
import { unwrap, withTimeout } from './api-call';
import { listDataJobs } from './generated/sdk/data-rules.gen';
import {
  getBars,
  getCompanyAnalysts,
  getCompanyHolders,
  getCompanyInsiders,
  getCompanyStatements,
  getDataCoverage,
  getHistoryCoverage,
  getIndexMembers,
  getMarketBreadth,
  getPriceFreshness,
  listCoverage,
  listIndices,
  getInstrumentNames,
  getInstrumentOverview,
  listInstruments,
  startIndexFetch,
} from './generated/sdk/market.gen';
import type {
  GetCompanyHoldersData,
  GetCompanyInsidersData,
  GetCompanyStatementsData,
} from './generated/types.gen';
import type {
  GetBarsData,
  IndexMembersView,
  IndexView,
  Job,
  ListCoverageData,
  ListInstrumentsData,
} from './models';

/**
 * An index the console can add whole: one whose history is in the lake
 * (`stored`, with today's member count), or one a source can fetch.
 */
export type MarketIndex = IndexView;

/** An index's members on a day. */
export type MarketIndexMembers = IndexMembersView;

/** Market data in the lake: bars, instruments, and coverage/freshness. */
/** How long the breadth card waits for an answer (the server answers within 1 s). */
export const BREADTH_TIMEOUT_MS = 20_000;

@Injectable({ providedIn: 'root' })
export class MarketService {
  bars(query: GetBarsData['query']) {
    return unwrap(getBars({ query }));
  }

  instruments(query?: ListInstrumentsData['query']) {
    return unwrap(listInstruments({ query }));
  }

  coverage(query?: ListCoverageData['query']) {
    return unwrap(listCoverage({ query }));
  }

  /** How many tickers have current daily prices, counted on the server. */
  priceFreshness() {
    return unwrap(getPriceFreshness());
  }

  /** When each scheduled data job last worked. */
  dataJobs() {
    return unwrap(listDataJobs());
  }

  /**
   * Market breadth from the lake (roadmap 23.14). Display only. The server
   * answers within a second (the last value, or "computing"), so a request
   * still open after `BREADTH_TIMEOUT_MS` fails instead of loading forever.
   */
  breadth(asOf?: string) {
    return withTimeout(
      unwrap(getMarketBreadth({ query: asOf ? { as_of: asOf } : undefined })),
      BREADTH_TIMEOUT_MS,
      t('Market breadth did not answer in time. Try again in a moment.'),
    );
  }

  /**
   * Every index that can be added whole, stored ones first.
   * Silent: the picker shows its own error state.
   */
  async indices(): Promise<MarketIndex[]> {
    return unwrap(listIndices({ headers: SILENT_HEADERS }));
  }

  /**
   * Queue the fetch of an index that is not stored yet (needs `lab.run`).
   * Silent: callers show the error.
   */
  fetchIndex(indexId: string): Promise<Job> {
    return unwrap(startIndexFetch({ path: { index_id: indexId }, headers: SILENT_HEADERS }));
  }

  /**
   * A stored index's members on `asOf` (today when omitted). One that is
   * not stored needs `fetchIndex` first. Silent: callers show the error.
   */
  indexMembers(indexId: string, asOf?: string | null): Promise<MarketIndexMembers> {
    return unwrap(
      getIndexMembers({
        path: { index_id: indexId },
        query: asOf ? { as_of: asOf } : undefined,
        headers: SILENT_HEADERS,
      }),
    );
  }

  /** Which paid data kinds (fundamentals, calendars, news, options) are stored at all. */
  dataCoverage() {
    return unwrap(getDataCoverage());
  }

  /** How far back prices, delisted names and statements go per market (REQ-LEAD-HIST-7). */
  historyCoverage() {
    return unwrap(getHistoryCoverage());
  }

  /** What people call these tickers. Silent: a missing name is not an error. */
  names(tickers: string[]) {
    return unwrap(getInstrumentNames({ query: { tickers }, headers: SILENT_HEADERS }));
  }

  /** The instrument page's facts next to the chart (REQ-UNIV-MKT-9). */
  instrumentOverview(ticker: string) {
    return unwrap(getInstrumentOverview({ path: { ticker } }));
  }

  /**
   * What Stonks holds about the company behind a ticker, now or as known on
   * `as_of` (REQ-UNIV-MKT-14). Silent: the panel shows its own errors.
   */
  companyStatements(ticker: string, query: GetCompanyStatementsData['query']) {
    return unwrap(getCompanyStatements({ path: { ticker }, query, headers: SILENT_HEADERS }));
  }

  companyInsiders(ticker: string, query: GetCompanyInsidersData['query']) {
    return unwrap(getCompanyInsiders({ path: { ticker }, query, headers: SILENT_HEADERS }));
  }

  companyAnalysts(ticker: string, query: { as_of?: string }) {
    return unwrap(getCompanyAnalysts({ path: { ticker }, query, headers: SILENT_HEADERS }));
  }

  companyHolders(ticker: string, query: GetCompanyHoldersData['query']) {
    return unwrap(getCompanyHolders({ path: { ticker }, query, headers: SILENT_HEADERS }));
  }
}
