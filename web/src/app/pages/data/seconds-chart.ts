import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { RawTradesService } from '../../api/raw-trades.service';
import { formatClock, formatDate, formatPrice } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { ChartSeries } from '../../shared/chart/chart-engine';
import { TimeSeriesChart } from '../../shared/chart/time-series-chart';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';

export const SECOND_STEPS = [1, 5, 15, 30] as const;

/**
 * Bars of 1, 5, 15 or 30 seconds built from the stored trades of one day
 * (REQ-LEAD-TICK-3), for looking only: strategies decide on minutes or
 * longer. A long day comes in parts, with a button to the next one.
 */
@Component({
  selector: 'app-seconds-chart',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [EmptyState, ErrorState, LoadingState, TimeSeriesChart, TranslatePipe],
  template: `
    <section aria-labelledby="seconds-title">
      <header>
        <h3 id="seconds-title">
          <span class="ticker">{{ ticker() }}</span>
          <span class="num">{{ date(day()) }}</span>
        </h3>
        <div class="field">
          <label for="seconds-step">{{ 'Seconds per bar' | t }}</label>
          <select id="seconds-step" class="input" (change)="setStep(+$any($event.target).value)">
            @for (s of steps; track s) {
              <option [value]="s" [selected]="s === step()">{{ s }}</option>
            }
          </select>
        </div>
      </header>
      @if (bars.error(); as err) {
        <app-error-state
          [title]="'Could not load the seconds' | t"
          [error]="err"
          (retry)="bars.reload()"
        />
      } @else if (!bars.hasValue()) {
        <app-loading-state [label]="'Loading the seconds' | t" [rows]="4" />
      } @else if (!bars.value().bars.length) {
        <app-empty-state
          [title]="'No trades here' | t"
          [message]="'This day holds quotes only, or its trades were pushed out by newer days.' | t"
        />
      } @else {
        <app-time-series-chart
          [ariaLabel]="
            'Price of {ticker} in bars of {n} seconds, with volume below'
              | t: { ticker: ticker(), n: step() }
          "
          [summary]="summary()"
          [series]="series()"
          [height]="260"
          [seconds]="true"
        />
        @if (after() || bars.value().truncated) {
          <div class="parts">
            @if (after()) {
              <button type="button" class="btn btn-ghost" (click)="after.set(null)">
                {{ 'Back to the start of the day' | t }}
              </button>
            }
            @if (bars.value().truncated) {
              <button type="button" class="btn" (click)="next()">
                {{ 'Show what follows' | t }}
              </button>
            }
          </div>
        }
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
      margin-top: var(--space-4);
    }
    header {
      display: flex;
      flex-wrap: wrap;
      align-items: end;
      justify-content: space-between;
      gap: var(--space-2) var(--space-4);
      margin-bottom: var(--space-3);
    }
    h3 {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      font-size: var(--text-md);
    }
    .field {
      min-width: 9rem;
    }
    .parts {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      margin-top: var(--space-2);
    }
  `,
})
export class SecondsChart {
  private readonly api = inject(RawTradesService);

  readonly ticker = input.required<string>();
  /** The stored day, YYYY-MM-DD. */
  readonly day = input.required<string>();

  protected readonly steps = SECOND_STEPS;
  protected readonly date = formatDate;
  protected readonly step = signal<number>(5);
  /** Where this part of the day starts; back to the open for another ticker or day. */
  protected readonly after = linkedSignal<string, string | null>({
    source: () => `${this.ticker()} ${this.day()}`,
    computation: () => null,
  });

  protected readonly bars = resource({
    params: () => ({
      ticker: this.ticker(),
      day: this.day(),
      step: this.step(),
      after: this.after(),
    }),
    loader: ({ params }) => this.api.bars(params.ticker, params.day, params.step, params.after),
  });

  protected setStep(step: number): void {
    this.step.set(step);
    this.after.set(null);
  }

  /** The bar after the last one shown. */
  protected next(): void {
    const last = this.bars.value()?.bars.at(-1);
    if (!last) return;
    const end = new Date(last.timestamp).getTime() + this.step() * 1000;
    this.after.set(new Date(end).toISOString());
  }

  protected readonly series = computed<ChartSeries[]>(() => {
    const bars = this.bars.value()?.bars ?? [];
    return [
      {
        id: 'price',
        label: t('Price'),
        kind: 'line',
        color: 'primary',
        format: 'number',
        points: bars.map((b) => ({ time: b.timestamp, value: b.close })),
      },
      {
        id: 'volume',
        label: t('Volume'),
        kind: 'area',
        color: 'muted',
        format: 'number',
        pane: 1,
        points: bars.map((b) => ({ time: b.timestamp, value: b.volume })),
      },
    ];
  });

  protected readonly summary = computed(() => {
    const bars = this.bars.value()?.bars ?? [];
    if (!bars.length) return null;
    const price = (v: number): string => formatPrice(v, null);
    return t('From {start} to {end}: low {low}, high {high}, last {last}.', {
      start: formatClock(bars[0].timestamp),
      end: formatClock(bars.at(-1)?.timestamp),
      low: price(bars.reduce((m, b) => Math.min(m, b.low), Infinity)),
      high: price(bars.reduce((m, b) => Math.max(m, b.high), -Infinity)),
      last: price(bars.at(-1)?.close ?? 0),
    });
  });
}
