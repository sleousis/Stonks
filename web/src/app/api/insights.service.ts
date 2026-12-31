import { Injectable, inject } from '@angular/core';

import { PortfolioContextService } from '../core/portfolio/portfolio-context.service';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  getBehaviourReport,
  getInsights,
  getInsightsTotals,
  getLookThrough,
  getPeriodReport,
  getStrategyAgreement,
  getTogether,
  getValueChange,
} from './generated/sdk/insights.gen';
import type { GetInsightsData, TogetherRequest, ValueChangeView } from './models';

/**
 * Portfolio insights for the picked portfolio (a synced broker account too):
 * allocation, exposure, P&L over periods and risk, and which active
 * strategies agree with each holding. Admins also get totals across every
 * book, never holdings.
 */
@Injectable({ providedIn: 'root' })
export class InsightsService {
  private readonly ctx = inject(PortfolioContextService);

  get(query?: GetInsightsData['query']) {
    return unwrap(getInsights({ query: { ...this.ctx.query(), ...query } }));
  }

  /** Why the value changed over a period: price, currency, trades, costs and
   * the rest per holding, with deposits apart and what is left over. */
  valueChange(period: ValueChangeView['period']) {
    return unwrap(getValueChange({ query: { ...this.ctx.query(), period } }));
  }

  agreement() {
    return unwrap(getStrategyAgreement({ query: this.ctx.query() }));
  }

  /**
   * Exposure with each held fund split into what it holds (roadmap 23.14):
   * your real weight in a sector, a country or one name.
   */
  lookThrough(top?: number) {
    return unwrap(getLookThrough({ query: { ...this.ctx.query(), top } }));
  }

  /**
   * What moves together and what carries the risk (REQ-BOOKS-TOG-1): the
   * picked portfolio, one of your watchlists or typed names. A read that
   * needs a body, so its error shows on the page and never as a toast.
   */
  together(body: TogetherRequest) {
    const scoped = body.source === 'portfolio' ? { ...body, ...this.ctx.query() } : body;
    return unwrap(getTogether({ body: scoped, headers: SILENT_HEADERS }));
  }

  /** One month (2026-03), quarter (2026-Q1) or year (2026) of the portfolio. */
  periodReport(period: string) {
    return unwrap(getPeriodReport({ query: { ...this.ctx.query(), period } }));
  }

  /** How you trade by hand: manual and synced trades as round trips. */
  behaviour(since?: string) {
    return unwrap(getBehaviourReport({ query: { ...this.ctx.query(), since: since ?? null } }));
  }

  /** Admins: asset-class allocation and exposure summed over every book. */
  totals() {
    return unwrap(getInsightsTotals());
  }
}
