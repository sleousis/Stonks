import { Injectable, inject } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { PortfolioContextService } from '../core/portfolio/portfolio-context.service';
import { allItems, unwrap } from './api-call';
import { listOptionUnderlyings } from './generated/sdk/features.gen';
import {
  getCoveredCallYields,
  getOptionChain,
  getOptionPayoff,
  getOptionVolatility,
  getOptionsBacktestResult,
  getOptionRun,
  listOptionRuns,
  listOptionStrategies,
  listOptionStructures,
  startOptionPaperRun,
  startOptionsBacktest,
  stopOptionRun,
} from './generated/sdk/options.gen';
import type { OptionPayoffRequest, OptionsBacktestRequest, StartPaperRun, StopRun } from './models';

/**
 * Options research: stored chains with Greeks, the options strategies and
 * structures, a structure's payoff, options backtests (a background job)
 * and the strategies that run each day on paper. Nothing here opens a real
 * position: that is `LiveService.startOptionRun`.
 */
@Injectable({ providedIn: 'root' })
export class OptionsService {
  private readonly ctx = inject(PortfolioContextService);

  underlyings() {
    return allItems((page) => unwrap(listOptionUnderlyings({ query: page })));
  }

  /** One expiry of a stored chain; the last stored day on or before `asOf`. */
  chain(underlying: string, asOf?: string | null, expiry?: string | null) {
    return unwrap(
      getOptionChain({
        path: { underlying },
        query: { as_of: asOf || undefined, expiry: expiry || undefined },
      }),
    );
  }

  /** The at-the-money term structure, expected moves and one expiry's skew. */
  volatility(underlying: string, asOf?: string | null, expiry?: string | null) {
    return unwrap(
      getOptionVolatility({
        path: { underlying },
        query: { as_of: asOf || undefined, expiry: expiry || undefined },
      }),
    );
  }

  strategies() {
    return unwrap(listOptionStrategies());
  }

  structures() {
    return unwrap(listOptionStructures());
  }

  /** A read sent as a POST; silent, because the panel shows its own error. */
  payoff(body: OptionPayoffRequest) {
    return unwrap(getOptionPayoff({ body, headers: SILENT_HEADERS }));
  }

  /** Covered call yield on the picked portfolio's holdings (research only). */
  coveredCalls(delta: number, dte: number) {
    return unwrap(getCoveredCallYields({ query: { ...this.ctx.query(), delta, dte } }));
  }

  /** Your strategies that run each day, on paper or with real money. */
  runs(portfolioId?: string) {
    return allItems((page) =>
      unwrap(listOptionRuns({ query: { ...page, portfolio_id: portfolioId } })),
    );
  }

  run(id: string) {
    return unwrap(getOptionRun({ path: { run_id: id } }));
  }

  startPaperRun(body: StartPaperRun) {
    return unwrap(startOptionPaperRun({ body }));
  }

  stopRun(id: string, body: StopRun) {
    return unwrap(stopOptionRun({ path: { run_id: id }, body }));
  }

  startBacktest(body: OptionsBacktestRequest) {
    return unwrap(startOptionsBacktest({ body }));
  }

  backtestResult(jobId: string) {
    return unwrap(getOptionsBacktestResult({ path: { job_id: jobId } }));
  }
}
