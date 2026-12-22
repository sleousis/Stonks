import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';

import { ChartsService } from '../../api/charts.service';
import type { ChartView, JournalTradeDetailView, JournalTradeView } from '../../api/models';
import { formatMoney } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import type { ChartSeries, PriceChartData, PriceMarker } from '../../shared/chart/chart-engine';
import { PriceChart } from '../../shared/chart/price-chart';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { dayOf, toCandles } from '../charts/chart-data';

/** Days of bars shown before the entry and after the last exit. */
export const CHART_PAD_DAYS = 10;

function shiftDay(iso: string, days: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/** The window of daily bars for a trade: its life with a few days either side. */
export function tradeWindow(
  trade: JournalTradeDetailView,
  today: string,
): { start: string; end: string } {
  const entry = dayOf(
    trade.legs.reduce((a, l) => (l.entry_at < a ? l.entry_at : a), trade.legs[0].entry_at),
  );
  const exits = trade.legs.map((l) => (l.exit_at ? dayOf(l.exit_at) : today));
  const last = exits.reduce((a, b) => (b > a ? b : a), entry);
  const end = shiftDay(last, CHART_PAD_DAYS);
  return { start: shiftDay(entry, -CHART_PAD_DAYS), end: end > today ? today : end };
}

/**
 * The trade on its daily bars (REQ-BOOKS-JRN-15): the entry and each exit
 * marked on their day (B for a buy, S for a sell), and the first stop as a
 * dashed line from the entry to the exit (or the last bar while open).
 */
export function tradeChartData(view: ChartView, trade: JournalTradeDetailView): PriceChartData {
  const candles = toCandles(view);
  const shown = new Set(candles.map((c) => c.time));
  const long = trade.side !== 'short';
  const markers: PriceMarker[] = [];
  const entryDay = dayOf(trade.legs[0].entry_at);
  if (shown.has(entryDay)) {
    markers.push({ time: entryDay, kind: long ? 'buy' : 'sell', text: long ? 'B' : 'S' });
  }
  for (const leg of trade.legs) {
    if (!leg.exit_at) continue;
    const day = dayOf(leg.exit_at);
    if (shown.has(day))
      markers.push({ time: day, kind: long ? 'sell' : 'buy', text: long ? 'S' : 'B' });
  }
  const overlays: ChartSeries[] = [];
  const stop = trade.legs.find((l) => l.stop_price !== null && l.stop_price !== undefined);
  if (stop) {
    const lastExit = trade.legs.every((l) => !l.is_open)
      ? trade.legs.reduce(
          (a, l) => (l.exit_at && dayOf(l.exit_at) > a ? dayOf(l.exit_at) : a),
          entryDay,
        )
      : (candles.at(-1)?.time ?? entryDay);
    const points = candles
      .filter((c) => c.time >= entryDay && c.time <= lastExit)
      .map((c) => ({ time: c.time, value: stop.stop_price as number }));
    if (points.length) {
      overlays.push({
        id: 'stop',
        label: t('First stop'),
        kind: 'line',
        color: 'loss',
        dashed: true,
        format: 'money',
        currency: stop.currency,
        points,
      });
    }
  }
  return { candles, overlays, markers, showVolume: false, currency: trade.legs[0]?.currency };
}

/** "Long AAPL.US from 2026-03-02 to 2026-03-05, first stop 95.00 USD." */
export function tradeChartSummary(trade: JournalTradeDetailView): string {
  const legs = trade.legs;
  const entry = dayOf(legs[0].entry_at);
  const exits = legs.filter((l) => l.exit_at).map((l) => dayOf(l.exit_at!));
  const stop = legs.find((l) => l.stop_price !== null && l.stop_price !== undefined);
  const side = trade.side === 'short' ? t('Short') : t('Long');
  const parts = [
    exits.length
      ? t('{side} {ticker} from {entry} to {exit}.', {
          side,
          ticker: trade.ticker,
          entry,
          exit: exits[exits.length - 1],
        })
      : t('{side} {ticker} from {entry}, still open.', { side, ticker: trade.ticker, entry }),
  ];
  const priced = (l: JournalTradeView, price: number) =>
    formatMoney(price, { currency: l.currency });
  const lastExit = legs.filter((l) => l.exit_at && l.exit_price != null).at(-1);
  parts.push(
    lastExit
      ? t('In at {in}, out at {out}.', {
          in: priced(legs[0], legs[0].entry_price),
          out: priced(lastExit, lastExit.exit_price as number),
        })
      : t('In at {in}.', { in: priced(legs[0], legs[0].entry_price) }),
  );
  if (stop) {
    parts.push(
      t('First stop {stop}.', {
        stop: formatMoney(stop.stop_price as number, { currency: stop.currency }),
      }),
    );
  }
  return parts.join(' ');
}

/** The price chart of one trade's period on the trade review page. */
@Component({
  selector: 'app-journal-trade-chart',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PriceChart, ErrorState, LoadingState],
  styleUrl: './journal.scss',
  template: `
    <section class="panel trade-chart" aria-labelledby="trade-chart-title">
      <div class="panel-head">
        <h2 id="trade-chart-title">{{ 'Price while held' | t }}</h2>
      </div>
      @if (chart.error(); as err) {
        <app-error-state
          [title]="'Could not load the prices' | t"
          [error]="err"
          (retry)="chart.reload()"
        />
      } @else if (!chart.hasValue()) {
        <app-loading-state [label]="'Loading the prices' | t" [rows]="3" />
      } @else if (data().candles.length === 0) {
        <p class="muted">{{ 'No daily prices are stored for the time of this trade.' | t }}</p>
      } @else {
        <app-price-chart
          [data]="data()"
          [ariaLabel]="summary()"
          [summary]="summary()"
          [height]="300"
        />
        <p class="muted">
          {{ 'B marks a buy and S a sell. The dashed line is the first stop.' | t }}
        </p>
      }
    </section>
  `,
})
export class JournalTradeChart {
  readonly trade = input.required<JournalTradeDetailView>();
  private readonly charts = inject(ChartsService);
  private readonly ctx = inject(PortfolioContextService);

  protected readonly chart = resource({
    params: () => {
      const trade = this.trade();
      return {
        ticker: trade.ticker,
        portfolio: this.ctx.selectedId(),
        ...tradeWindow(trade, new Date().toISOString().slice(0, 10)),
      };
    },
    loader: ({ params }) =>
      this.charts.chart(params.ticker, { start: params.start, end: params.end, limit: 1000 }),
  });

  protected readonly data = computed<PriceChartData>(() => {
    const view = this.chart.hasValue() ? this.chart.value() : undefined;
    return view?.bars
      ? tradeChartData(view, this.trade())
      : { candles: [], overlays: [], markers: [], showVolume: false, currency: null };
  });
  protected readonly summary = computed(() => tradeChartSummary(this.trade()));
}
