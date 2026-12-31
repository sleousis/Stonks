import { Injectable, inject } from '@angular/core';

import { PortfolioContextService } from '../core/portfolio/portfolio-context.service';
import { unwrap } from './api-call';
import {
  compareCharts,
  fetchChartData,
  getChart,
  getForecastFan,
  getReturnLines,
  listFanModels,
} from './generated/sdk/charts.gen';
import type { CompareChartsData, GetChartData } from './models';

/**
 * A price chart's data: bars, your fills in the picked portfolio, and
 * strategy signals; and several tickers compared on one scale with their
 * drawdown and rolling Sharpe.
 */
@Injectable({ providedIn: 'root' })
export class ChartsService {
  private readonly ctx = inject(PortfolioContextService);

  chart(ticker: string, query?: GetChartData['query']) {
    return unwrap(getChart({ path: { ticker }, query: { ...this.ctx.query(), ...query } }));
  }

  /** Queue a fetch of a ticker's missing daily bars (REQ-UNIV-MKT-10, `lab.run`). */
  fetch(ticker: string) {
    return unwrap(fetchChartData({ path: { ticker } }));
  }

  compare(tickers: readonly string[], query?: Omit<CompareChartsData['query'], 'tickers'>) {
    return unwrap(compareCharts({ query: { ...query, tickers: tickers.join(',') } }));
  }

  /** Tickers and strategies as growth of 1 over exactly a chart's dates (REQ-LEAD-GAP-8). */
  returns(
    lines: readonly { kind: 'ticker' | 'strategy'; id: string }[],
    start: string,
    end: string,
  ) {
    const ids = (kind: string) =>
      lines
        .filter((l) => l.kind === kind)
        .map((l) => l.id)
        .join(',');
    return unwrap(
      getReturnLines({
        query: { start, end, tickers: ids('ticker'), strategies: ids('strategy') },
      }),
    );
  }

  /** A model's forecast fan for a ticker: traders and admins only (REQ-ADV-FCAST-13). */
  forecast(ticker: string, model?: string, horizon?: number) {
    return unwrap(getForecastFan({ path: { ticker }, query: { model, horizon } }));
  }

  forecastModels() {
    return unwrap(listFanModels());
  }
}
