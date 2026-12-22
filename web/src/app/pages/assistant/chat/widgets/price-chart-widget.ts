import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';

import type { Widget } from '../../../../api/assistant-events';
import { formatPrice } from '../../../../core/format/format';
import { TimeSeriesChart } from '../../../../shared/chart/time-series-chart';
import { MdTable } from '../../../../shared/markdown/md-table';
import { escapeHtml } from '../../../../shared/markdown/sanitize';
import { COPY } from '../copy';
import { asPriceChart, isoDay } from './widget-data';
import { WIDGET_STYLES } from './widget-styles';
import { t } from '../../../../core/i18n/translate';

/** "AAPL.US, daily closes, 2026-06-01 to 2026-12-05, last 189.50 USD" (CHAT-GENUI-20). */
export function chartName(
  ticker: string,
  interval: string,
  first: string,
  last: string,
  lastValue: string,
): string {
  const step = interval === '1d' ? t('daily closes') : t('{interval} closes', { interval });
  return t('{ticker}, {step}, {first} to {last}, last {value}', {
    ticker,
    step,
    first,
    last,
    value: lastValue,
  });
}

/**
 * A price chart from tool data (CHAT-GENUI-2), at least 200 px tall with tap
 * read-outs (CHAT-PHONE-5), captioned adjusted or unadjusted (CHAT-GENUI-23),
 * with Show as table holding the same data (CHAT-GENUI-20).
 */
@Component({
  selector: 'app-price-chart-widget',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TimeSeriesChart, MdTable],
  template: `
    @if (data(); as d) {
      <p class="caption">
        <span>{{ adjusted() }}</span>
        <span class="num">{{ d.interval }}</span>
      </p>
      @if (asTable()) {
        <app-md-table [head]="head" [rows]="rows()" [caption]="name()" />
      } @else {
        <app-time-series-chart
          [ariaLabel]="name()"
          [summary]="name()"
          [series]="series()"
          [height]="220"
        />
      }
      <button
        type="button"
        class="ghost"
        [attr.aria-pressed]="asTable()"
        (click)="asTable.set(!asTable())"
      >
        {{ asTable() ? showChart : showTable }}
      </button>
    }
  `,
  styles: [
    WIDGET_STYLES,
    `
      .caption {
        display: flex;
        gap: var(--space-2);
        margin: 0 0 var(--space-1);
        color: var(--muted);
        font-size: var(--text-xs);
      }
      app-time-series-chart {
        display: block;
        min-height: 200px;
      }
    `,
  ],
})
export class PriceChartWidget {
  readonly widget = input.required<Widget>();
  protected readonly asTable = signal(false);
  protected readonly showTable = COPY['C-TOOL-18'];
  protected readonly showChart = COPY['C-TOOL-18-chart'];
  protected readonly head = [
    { html: escapeHtml(t('Date')), text: t('Date') },
    { html: escapeHtml(t('Close')), text: t('Close') },
  ];
  protected readonly data = computed(() => asPriceChart(this.widget().data));
  protected readonly adjusted = computed(() => {
    const adjusted = this.widget().caption?.adjusted ?? this.data()?.adjusted ?? true;
    return adjusted ? COPY['C-TOOL-19-adjusted'] : COPY['C-TOOL-19-unadjusted'];
  });
  protected readonly series = computed(() => {
    const d = this.data();
    if (!d) return [];
    return [
      {
        id: 'close',
        label: d.ticker,
        kind: 'line' as const,
        color: 'primary' as const,
        format: 'money' as const,
        currency: d.currency,
        points: d.points.map((p) => ({ time: isoDay(p.t), value: p.close })),
      },
    ];
  });
  protected readonly rows = computed(() =>
    (this.data()?.points ?? []).map((p) => {
      const day = isoDay(p.t);
      const v = formatPrice(p.close, this.data()?.currency);
      return [
        { html: escapeHtml(day), text: day },
        { html: escapeHtml(v), text: v },
      ];
    }),
  );
  protected readonly name = computed(() => {
    const d = this.data();
    if (!d || !d.points.length)
      return d ? t('{ticker}, no prices', { ticker: d.ticker }) : t('Price chart');
    const first = isoDay(d.points[0].t);
    const lastPoint = d.points[d.points.length - 1];
    const lastValue = formatPrice(lastPoint.close, d.currency);
    return chartName(d.ticker, d.interval, first, isoDay(lastPoint.t), lastValue);
  });
}

export function acceptsPriceChart(w: Widget): boolean {
  const d = asPriceChart(w.data);
  return d !== null && d.points.length > 0;
}
