import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  afterRenderEffect,
  computed,
  inject,
  input,
  signal,
  viewChild,
} from '@angular/core';

import {
  formatClock,
  formatMoney,
  formatNumber,
  formatPercent,
  formatPoint,
  moneyHidden,
} from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ThemeService } from '../../core/theme/theme.service';
import {
  CHART_ENGINE,
  type ChartHandle,
  type ChartSeries,
  type ChartTheme,
  type CrosshairReadout,
} from './chart-engine';
import { readChartTheme } from './chart-theme';
import { ChartViewButtons, type ChartViewState } from './chart-view';

/**
 * Time-series chart (equity, drawdown, prices) behind the ChartEngine seam.
 * Resizes with its container, follows the theme, and shows a legend with the
 * values under the crosshair (tap-and-hold on touch screens).
 *
 *   <app-time-series-chart
 *     ariaLabel="Portfolio value and drawdown"
 *     [summary]="chartSummary()"
 *     [series]="[{ id: 'equity', label: 'Value', kind: 'line', color: 'brass', format: 'money', currency, points }]"
 *   />
 */
@Component({
  selector: 'app-time-series-chart',
  imports: [ChartViewButtons, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[style.--chart-h.px]': 'height()' },
  template: `
    <figure>
      <figcaption class="legend">
        @if (readoutTime(); as t) {
          <span class="time num">{{ t }}</span>
        }
        @for (item of legend(); track item.id) {
          <span class="item">
            <span
              class="swatch"
              [attr.data-color]="item.color"
              [class.dashed]="item.dashed"
              aria-hidden="true"
            ></span>
            {{ item.label | t }} <strong class="num">{{ item.value }}</strong>
          </span>
        }
      </figcaption>
      @if (failed()) {
        <div class="failed" role="alert">
          @if (summary()) {
            <p class="failed-summary">{{ summary() | t }}</p>
          }
          <p class="failed-hint">{{ 'The chart could not load. Reload the page.' | t }}</p>
        </div>
      }
      <div
        #plot
        class="plot"
        role="img"
        [class.gone]="failed()"
        [attr.aria-label]="ariaLabel() | t"
      ></div>
      @if (!failed()) {
        <app-chart-view-buttons [state]="view()" (moved)="handle()?.move($event)" />
      }
      @if (summary() && !failed()) {
        <p class="visually-hidden">{{ summary() | t }}</p>
      }
    </figure>
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
      min-width: 0;
    }
    figure {
      margin: 0;
    }
    .legend {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1) var(--space-4);
      min-height: 22px;
      margin-bottom: var(--space-2);
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
    .time {
      color: var(--muted);
    }
    .item {
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    strong {
      color: var(--ink);
      font-weight: var(--weight-semibold);
    }
    .swatch {
      width: 10px;
      height: 3px;
      border-radius: var(--radius-xs);
      background: var(--muted);
    }
    .swatch[data-color='brass'] {
      background: var(--brass);
    }
    .swatch[data-color='primary'] {
      background: var(--accent);
    }
    .swatch[data-color='gain'] {
      background: var(--up);
    }
    .swatch[data-color='loss'] {
      background: var(--down);
    }
    .swatch[data-color='info'] {
      background: var(--accent);
    }
    .swatch[data-color='warn'] {
      background: var(--warn);
    }
    .swatch[data-color='violet'] {
      background: var(--chart-violet);
    }
    .swatch[data-color='ink'] {
      background: var(--ink-2);
    }
    .swatch.dashed {
      width: 14px;
      background: repeating-linear-gradient(
        90deg,
        var(--swatch, currentColor) 0 4px,
        transparent 4px 7px
      );
    }
    .swatch.dashed[data-color='primary'] {
      --swatch: var(--accent);
    }
    .swatch.dashed[data-color='info'] {
      --swatch: var(--accent);
    }
    .swatch.dashed[data-color='warn'] {
      --swatch: var(--warn);
    }
    .swatch.dashed[data-color='violet'] {
      --swatch: var(--chart-violet);
    }
    .swatch.dashed[data-color='ink'] {
      --swatch: var(--ink-2);
    }
    .swatch.dashed[data-color='muted'] {
      --swatch: var(--muted);
    }
    .failed {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-4);
      border: 1px dashed var(--rule-control);
      border-radius: var(--radius-md);
      background: var(--sunk);
      font-size: var(--text-sm);
    }
    .failed-summary {
      color: var(--ink);
    }
    .failed-hint {
      color: var(--ink-2);
    }
    .plot.gone {
      display: none;
    }
    .plot {
      position: relative;
      height: var(--chart-h, 280px);
    }
    @include bp.phone {
      .plot {
        height: calc(var(--chart-h, 280px) * 0.8);
      }
    }
  `,
})
export class TimeSeriesChart {
  readonly series = input.required<readonly ChartSeries[]>();
  /** Short name of the chart for screen readers. */
  readonly ariaLabel = input.required<string>();
  /** One or two sentences with the takeaway (latest value, change, worst drawdown). */
  readonly summary = input.required<string | null>();
  /** Plot height in px on tablet/desktop; phones use 80%. */
  readonly height = input(280);
  /** The exchange's zone, so an intraday point shows its local time too. */
  readonly exchangeZone = input<string | null>(null);
  /** Bars shorter than a minute: the time under the crosshair shows its seconds. */
  readonly seconds = input(false);

  private readonly plot = viewChild.required<ElementRef<HTMLElement>>('plot');
  private readonly loadEngine = inject(CHART_ENGINE);
  private readonly theme = inject(ThemeService);
  private readonly doc = inject(DOCUMENT);
  protected readonly handle = signal<ChartHandle | null>(null);
  /** What the view buttons can do now. */
  protected readonly view = signal<ChartViewState | null>(null);
  private readonly readout = signal<CrosshairReadout>({ time: null, values: null });
  /** The engine chunk failed to load (often right after a deploy). */
  protected readonly failed = signal(false);

  protected readonly readoutTime = computed(() => {
    const time = this.readout().time;
    if (time && this.seconds()) return formatClock(time);
    return time ? formatPoint(time, this.exchangeZone()) : null;
  });
  protected readonly legend = computed(() => {
    const values = this.readout().values;
    return this.series().map((s) => {
      const last = s.points.at(-1)?.value;
      const value = values ? values.get(s.id) : last;
      return {
        id: s.id,
        label: s.label,
        color: s.color,
        dashed: !!s.dashed,
        value: fmt(value, s),
      };
    });
  });

  constructor() {
    let destroyed = false;
    let created: ChartHandle | null = null;
    inject(DestroyRef).onDestroy(() => {
      destroyed = true;
      created?.destroy();
    });

    this.loadEngine()
      .then((engine) => {
        if (destroyed) return;
        created = engine.create(this.plot().nativeElement, this.readTheme());
        created.onCrosshair((r) => this.readout.set(r));
        created.onView((v) => this.view.set(v));
        this.handle.set(created);
      })
      .catch((err: unknown) => {
        console.error('chart engine failed to load', err);
        if (!destroyed) this.failed.set(true);
      });

    afterRenderEffect(() => {
      moneyHidden(); // the money axis masks its labels while money is hidden
      this.handle()?.setSeries(this.series());
    });
    afterRenderEffect(() => {
      this.theme.resolved();
      this.handle()?.setTheme(this.readTheme());
    });
  }

  private readTheme(): ChartTheme {
    return readChartTheme(this.doc);
  }
}

function fmt(value: number | undefined, series: ChartSeries): string {
  const { format } = series;
  if (value === undefined) return '–';
  if (format === 'money') return formatMoney(value, { currency: series.currency });
  if (format === 'percent') return formatPercent(value);
  return formatNumber(value, { digits: 2 });
}
