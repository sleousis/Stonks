import type { Provider } from '@angular/core';

import {
  CHART_ENGINE,
  type ChartEngine,
  type ChartHandle,
  type ChartSeries,
  type PriceChartData,
  type PriceChartHandle,
} from '../app/shared/chart/chart-engine';
import type { ChartMove, ChartViewState } from '../app/shared/chart/chart-view';

/** Records what a TimeSeriesChart would draw; jsdom has no canvas. */
export class FakeChartEngine implements ChartEngine {
  readonly series: (readonly ChartSeries[])[] = [];
  readonly prices: PriceChartData[] = [];
  /** Moves the view buttons asked for. */
  readonly moves: ChartMove[] = [];
  /** Says what can move, as the engine does after a zoom. */
  tellView: (state: ChartViewState | null) => void = () => undefined;

  create(): ChartHandle {
    return {
      setSeries: (s) => this.series.push(s),
      setTheme: () => undefined,
      onCrosshair: () => undefined,
      move: (m) => this.moves.push(m),
      onView: (tell) => (this.tellView = tell),
      destroy: () => undefined,
    };
  }

  createPrice(): PriceChartHandle {
    return {
      setData: (d) => this.prices.push(d),
      setTheme: () => undefined,
      onCrosshair: () => undefined,
      move: (m) => this.moves.push(m),
      onView: (tell) => (this.tellView = tell),
      destroy: () => undefined,
    };
  }

  /** What the last price chart drew. */
  get lastPrice(): PriceChartData | undefined {
    return this.prices.at(-1);
  }

  get last(): readonly ChartSeries[] | undefined {
    return this.series.at(-1);
  }
}

export function provideFakeChart(engine = new FakeChartEngine()): Provider {
  return { provide: CHART_ENGINE, useValue: () => Promise.resolve(engine) };
}
