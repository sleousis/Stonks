import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  model,
  resource,
  signal,
} from '@angular/core';

import type { BarView } from '../../api/models';
import { MarketService } from '../../api/market.service';
import {
  formatNumber,
  formatPercent,
  formatPoint,
  formatPrice,
  toneClass,
} from '../../core/format/format';
import type { ChartSeries } from '../../shared/chart/chart-engine';
import { TimeSeriesChart } from '../../shared/chart/time-series-chart';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepLoaded, loadedAt } from '../../shared/ui/data-table/keep-latest';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { barTime } from './coverage-panel';
import { intervalLabel } from './data-labels';
import { EmptyDataHints } from './empty-data';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

const INTRADAY = /^\d+(m|h)$/;

/** ISO date one year before `now`, the chart's default start. */
export function yearAgo(now: Date = new Date()): string {
  const d = new Date(now);
  d.setUTCFullYear(d.getUTCFullYear() - 1);
  return d.toISOString().slice(0, 10);
}

/** Chart point time: `YYYY-MM-DD` for daily and weekly bars, the ISO timestamp intraday. */
export function pointTime(bar: BarView, interval: string): string {
  return INTRADAY.test(interval) ? bar.timestamp : bar.timestamp.slice(0, 10);
}

/** Close (and volume) for one ticker and interval over a date range. */
@Component({
  selector: 'app-price-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    DataTable,
    TimeSeriesChart,
    LoadingState,
    EmptyState,
    ErrorState,
    RefreshNote,
    TickerInput,
  ],
  styleUrls: ['./data-shared.scss', './price-panel.scss'],
  template: `
    <section class="page-section section-flush" aria-labelledby="price-title">
      <div class="section-head">
        <h2 id="price-title">
          {{ 'Prices' | t }}
          @if (ticker(); as t) {
            <span class="count">{{ t }}, {{ intervalName(interval()) }}</span>
          }
        </h2>
        @if (shown()?.truncated) {
          <span class="muted count">{{
            'Showing the latest {n} prices' | t: { n: shown()?.bars?.length ?? 0 }
          }}</span>
        }
      </div>
      <form class="filters" (submit)="$event.preventDefault()">
        <app-ticker-input
          [label]="'Ticker' | t"
          idPrefix="price-ticker"
          [single]="true"
          [tickers]="ticker() ? [ticker()!] : []"
          (tickersChange)="ticker.set($event[0] ?? null)"
        />
        <div class="field">
          <label for="price-interval">{{ 'Interval' | t }}</label>
          <select
            id="price-interval"
            class="input"
            [value]="interval()"
            (change)="interval.set($any($event.target).value)"
          >
            @for (code of intervals(); track code) {
              <option [value]="code" [selected]="code === interval()">
                {{ intervalName(code) }}
              </option>
            }
          </select>
        </div>
        <div class="field">
          <label for="price-start">{{ 'From' | t }}</label>
          <input
            id="price-start"
            class="input num"
            type="date"
            [value]="start()"
            [max]="end() || null"
            (change)="start.set($any($event.target).value)"
          />
        </div>
        <div class="field">
          <label for="price-end">{{ 'To' | t }}</label>
          <input
            id="price-end"
            class="input num"
            type="date"
            [value]="end()"
            [min]="start() || null"
            (change)="end.set($any($event.target).value)"
          />
        </div>
      </form>

      @if (shown() && bars.error()) {
        <app-refresh-note [at]="readAt()" (retry)="bars.reload()" />
      }
      @if (!ticker()) {
        <app-empty-state
          [title]="empty() ? ('No price data yet' | t) : ('Choose a ticker' | t)"
          [message]="
            empty()
              ? (hints.firstLoad() | t)
              : ('Pick one from Instruments or Coverage, or search for it above.' | t)
          "
        />
      } @else if (shown() ? null : bars.error(); as err) {
        <app-error-state
          [title]="'Could not load prices' | t"
          [error]="err"
          (retry)="bars.reload()"
        />
      } @else if (!shown()) {
        <app-loading-state [label]="'Loading prices' | t" [rows]="6" />
      } @else if (shown()!.bars.length === 0) {
        <app-empty-state
          [title]="
            'No {interval} prices for {ticker} in this range'
              | t: { interval: interval(), ticker: ticker() ?? '' }
          "
          [message]="hints.noPrices() | t"
        />
      } @else {
        @if (stats(); as s) {
          <dl class="stats">
            <div>
              <dt>{{ 'Last close' | t }}</dt>
              <dd class="num">{{ s.last }}</dd>
            </div>
            <div>
              <dt>{{ 'Change' | t }}</dt>
              <dd class="num" [class]="s.changeTone">{{ s.change }}</dd>
            </div>
            <div>
              <dt>{{ 'High' | t }}</dt>
              <dd class="num">{{ s.high }}</dd>
            </div>
            <div>
              <dt>{{ 'Low' | t }}</dt>
              <dd class="num">{{ s.low }}</dd>
            </div>
            <div>
              <dt>{{ 'Bars' | t }}</dt>
              <dd class="num">{{ s.count }}</dd>
            </div>
          </dl>
        }
        <div class="chart">
          <app-time-series-chart
            [ariaLabel]="'{ticker} close price, with volume below' | t: { ticker: ticker() ?? '' }"
            [summary]="summary()"
            [series]="series()"
            [height]="340"
            [exchangeZone]="exchangeZone()"
          />
        </div>
        <!-- The chart's numbers for the keyboard and screen readers (REQ-DATA-SURF-13). -->
        <details class="as-table" (toggle)="tableOpen.set($any($event.target).open)">
          <summary>
            <span class="disclosure-chev" aria-hidden="true"></span>
            {{ 'Show the prices as a table' | t }}
          </summary>
          @if (tableOpen()) {
            <app-data-table
              urlKey="prices"
              [caption]="'Prices of {ticker}, newest first' | t: { ticker: ticker() ?? '' }"
              [rows]="newestFirst()"
              [columns]="barColumns"
              [rowKey]="barKey"
              [pageSize]="25"
              filter="off"
              density="compact"
            />
          }
        </details>
      }
    </section>
  `,
})
export class PricePanel {
  private readonly market = inject(MarketService);

  readonly ticker = model<string | null>(null);
  readonly interval = model('1d');
  /** No prices are stored at all: say so instead of asking for a ticker. */
  readonly empty = input(false);
  readonly intervals = input<readonly string[]>(['1d']);
  protected readonly intervalName = intervalLabel;
  protected readonly hints = inject(EmptyDataHints);
  /** Bump to refetch (after a data update). */
  readonly refresh = input(0);

  protected readonly start = signal(yearAgo());
  protected readonly end = signal('');

  protected readonly bars = resource({
    params: () => {
      const ticker = this.ticker();
      this.refresh();
      if (!ticker) return undefined;
      return {
        ticker,
        interval: this.interval(),
        start: this.start() || undefined,
        end: this.end() || undefined,
      };
    },
    loader: ({ params }) => this.market.bars(params),
  });
  /** A failed refresh keeps the prices of the same ticker and range (REQ-DATA-SURF-12). */
  protected readonly shown = keepLoaded(this.bars, () =>
    [this.ticker(), this.interval(), this.start(), this.end()].join('|'),
  );
  protected readonly readAt = loadedAt(this.bars);

  /** What the prices are in, as the server names it. */
  private readonly currency = computed(() => this.shown()?.currency ?? null);

  private readonly closes = computed(() => {
    const got = this.shown();
    if (!got) return [];
    const interval = got.interval;
    return got.bars
      .filter((b) => b.close != null)
      .map((b) => ({ time: pointTime(b, interval), close: b.close as number, volume: b.volume }));
  });

  protected readonly series = computed<ChartSeries[]>(() => {
    const rows = this.closes();
    const series: ChartSeries[] = [
      {
        id: 'close',
        label: t('Close'),
        kind: 'line',
        color: 'primary',
        format: 'money',
        currency: this.currency(),
        points: rows.map((r) => ({ time: r.time, value: r.close })),
      },
    ];
    if (rows.some((r) => r.volume != null && r.volume > 0)) {
      series.push({
        id: 'volume',
        label: t('Volume'),
        kind: 'area',
        color: 'muted',
        pane: 1,
        format: 'number',
        points: rows.map((r) => ({ time: r.time, value: r.volume ?? 0 })),
      });
    }
    return series;
  });

  protected readonly exchangeZone = computed(() => this.shown()?.exchange_time_zone ?? null);

  protected readonly tableOpen = signal(false);
  protected readonly newestFirst = computed(() => [...(this.shown()?.bars ?? [])].reverse());
  protected readonly barKey = (b: BarView) => b.timestamp;
  protected readonly barColumns: TableColumn<BarView>[] = [
    {
      key: 'timestamp',
      label: msg('Day'),
      format: 'date',
      display: (b) => barTime(b.timestamp, this.interval()),
      mobile: 'title',
      hoist: 'never',
    },
    {
      key: 'close',
      label: msg('Close'),
      format: 'price',
      currency: () => this.currency(),
      mobile: 'figure',
      hoist: 'never',
    },
    { key: 'open', label: msg('Open'), format: 'price', currency: () => this.currency() },
    { key: 'high', label: msg('High'), format: 'price', currency: () => this.currency() },
    { key: 'low', label: msg('Low'), format: 'price', currency: () => this.currency() },
    { key: 'volume', label: msg('Volume'), format: 'integer' },
  ];

  protected readonly stats = computed(() => {
    const rows = this.closes();
    const first = rows[0];
    const last = rows.at(-1);
    if (!first || !last) return null;
    const closes = rows.map((r) => r.close);
    const change = first.close ? last.close / first.close - 1 : null;
    return {
      last: formatPrice(last.close, this.currency()),
      change: formatPercent(change, { signed: true }),
      changeTone: toneClass(change),
      high: formatPrice(Math.max(...closes), this.currency()),
      low: formatPrice(Math.min(...closes), this.currency()),
      count: formatNumber(rows.length),
    };
  });

  protected readonly summary = computed(() => {
    const rows = this.closes();
    const first = rows[0];
    const last = rows.at(-1);
    const s = this.stats();
    if (!first || !last || !s) return null;
    return (
      t('{ticker} {interval} closes from {from} to {to}: ', {
        ticker: this.ticker() ?? '',
        interval: this.interval(),
        from: formatPoint(first.time),
        to: formatPoint(last.time),
      }) +
      t('{first} to {last} ({change}), high {high}, low {low}, {count} prices.', {
        first: formatPrice(first.close, this.currency()),
        last: s.last,
        change: s.change,
        high: s.high,
        low: s.low,
        count: s.count,
      })
    );
  });
}
