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
  formatNumber,
  formatPercent,
  formatPoint,
  formatPrice,
  moneyHidden,
} from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ThemeService } from '../../core/theme/theme.service';
import {
  CHART_ENGINE,
  type Candle,
  type PriceChartData,
  type PriceChartHandle,
  type PriceReadout,
} from './chart-engine';
import { readChartTheme } from './chart-theme';
import { ChartViewButtons, type ChartViewState } from './chart-view';

/**
 * Candlestick chart of one ticker behind the ChartEngine seam: candles,
 * volume, overlay lines (moving averages) and markers (your fills, strategy
 * signals), with volume in its own pane below. The legend reads open,
 * high, low, close and volume at the crosshair (tap and hold on a phone),
 * else of the last bar; on phones it is one line that scrolls sideways
 * (F66). With a mouse the same figures also float beside the pointer
 * (F65). The library loads only when a chart first shows.
 *
 *   <app-price-chart ariaLabel="AAPL.US daily candles" [summary]="summary()" [data]="data()" />
 */
@Component({
  selector: 'app-price-chart',
  imports: [ChartViewButtons, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[style.--chart-h.px]': 'height()' },
  template: `
    <figure>
      <!-- On phones the legend is one line that scrolls sideways, so it takes
           focus for keyboard scrolling (axe scrollable-region-focusable). -->
      <!-- The keyboard path to the last bar's values (REQ-UNIV-MKT-12): Tab
           reaches the legend, which names the bar in words. -->
      <figcaption class="legend" tabindex="0" role="group" [attr.aria-label]="legendLabel()">
        @if (bar(); as b) {
          <span class="time num">{{ time(b.time) }}</span>
          <span class="ohlc num">
            <span>O {{ price(b.open) }}</span>
            <span>H {{ price(b.high) }}</span>
            <span>L {{ price(b.low) }}</span>
            <span [class.gain]="b.close >= b.open" [class.loss]="b.close < b.open"
              >C {{ price(b.close) }} {{ change(b) }}</span
            >
            @if (b.volume !== null) {
              <span class="muted">V {{ volume(b.volume) }}</span>
            }
          </span>
        }
        @for (o of overlays(); track o.id) {
          <span class="item">
            <span class="swatch" [attr.data-color]="o.color" aria-hidden="true"></span>
            {{ o.label | t }} <strong class="num">{{ o.value }}</strong>
          </span>
        }
      </figcaption>
      @if (failed()) {
        <div class="failed" role="alert">
          @if (summary()) {
            <p>{{ summary() | t }}</p>
          }
          <p class="muted">{{ 'The chart could not load. Reload the page.' | t }}</p>
        </div>
      }
      <div class="plot-wrap" [class.gone]="failed()">
        <div #plot class="plot" role="img" [attr.aria-label]="ariaLabel() | t"></div>
        <!-- The figures under the pointer, beside it (F65). The legend above
             says the same for screen readers and phones. -->
        @if (pointer(); as p) {
          <div
            class="pointer-readout num"
            aria-hidden="true"
            [style.left.px]="p.left"
            [style.right.px]="p.right"
            [style.top.px]="p.top"
          >
            <span class="time">{{ time(p.bar.time) }}</span>
            <span>O {{ price(p.bar.open) }}</span>
            <span>H {{ price(p.bar.high) }}</span>
            <span>L {{ price(p.bar.low) }}</span>
            <span [class.gain]="p.bar.close >= p.bar.open" [class.loss]="p.bar.close < p.bar.open"
              >C {{ price(p.bar.close) }} {{ change(p.bar) }}</span
            >
            @if (p.bar.volume !== null) {
              <span class="muted">V {{ volume(p.bar.volume) }}</span>
            }
          </div>
        }
      </div>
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
      /* Tab stops here (REQ-UNIV-MKT-12), so it is a full target. */
      min-height: 24px;
      margin-bottom: var(--space-2);
      font-size: var(--text-sm);
      color: var(--ink-2);
      @include bp.coarse {
        align-items: center;
        min-height: var(--touch-min);
      }
    }
    .time {
      color: var(--muted);
    }
    .ohlc {
      display: inline-flex;
      flex-wrap: wrap;
      gap: 0 var(--space-3);
      color: var(--ink);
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
    .swatch[data-color='primary'] {
      background: var(--accent);
    }
    .swatch[data-color='info'] {
      background: var(--accent);
    }
    .swatch[data-color='violet'] {
      background: var(--chart-violet);
    }
    .swatch[data-color='ink'] {
      background: var(--ink-2);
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
    .plot-wrap {
      position: relative;
    }
    .plot-wrap.gone {
      display: none;
    }
    .plot {
      position: relative;
      height: var(--chart-h, 420px);
    }
    /* A small card beside the pointer: figures in a column, on the raised
       surface with a soft shadow, never catching the pointer itself. */
    .pointer-readout {
      position: absolute;
      z-index: var(--z-float);
      display: grid;
      gap: 2px;
      min-width: 8.5rem;
      padding: var(--space-2) var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--raise);
      box-shadow: var(--shadow-overlay);
      color: var(--ink);
      font-size: var(--text-xs);
      pointer-events: none;
    }
    .pointer-readout .time {
      color: var(--muted);
    }
    .gain {
      color: var(--up);
    }
    .loss {
      color: var(--down);
    }
    @include bp.phone {
      .plot {
        height: calc(var(--chart-h, 420px) * 0.75);
      }
      /* One line that scrolls sideways, so it never wraps under the bottom
         bar (F66); a finger covers the pointer, so no floating card. */
      .legend {
        align-items: center;
        min-height: var(--touch-min);
        flex-wrap: nowrap;
        overflow-x: auto;
        scrollbar-width: none;
        white-space: nowrap;
      }
      .legend::-webkit-scrollbar {
        display: none;
      }
      .ohlc {
        flex-wrap: nowrap;
      }
      .item {
        flex: none;
      }
      .pointer-readout {
        display: none;
      }
    }
    @media (hover: none) {
      .pointer-readout {
        display: none;
      }
    }
  `,
})
export class PriceChart {
  readonly data = input.required<PriceChartData>();
  readonly ariaLabel = input.required<string>();
  /** One or two sentences: the last close, the change over the range, the marks. */
  readonly summary = input.required<string | null>();
  /** Plot height in px on tablet and desktop; phones use 75%. */
  readonly height = input(420);

  private readonly plot = viewChild.required<ElementRef<HTMLElement>>('plot');
  private readonly loadEngine = inject(CHART_ENGINE);
  private readonly theme = inject(ThemeService);
  private readonly doc = inject(DOCUMENT);
  protected readonly handle = signal<PriceChartHandle | null>(null);
  /** What the view buttons can do now. */
  protected readonly view = signal<ChartViewState | null>(null);
  private readonly readout = signal<PriceReadout>({ time: null, candle: null, overlays: null });
  protected readonly failed = signal(false);

  /** The bar under the crosshair, else the last one. */
  protected readonly bar = computed<Candle | null>(
    () => this.readout().candle ?? this.data().candles.at(-1) ?? null,
  );
  /** The readout card beside the pointer: right of it, or left on the right half. */
  protected readonly pointer = computed(() => {
    const r = this.readout();
    if (!r.candle || !r.point) return null;
    const width = this.plot().nativeElement.clientWidth;
    const gap = 16;
    const flip = width > 0 && r.point.x > width / 2;
    return {
      bar: r.candle,
      left: flip ? null : r.point.x + gap,
      right: flip ? width - r.point.x + gap : null,
      top: Math.max(0, r.point.y - 48),
    };
  });
  protected readonly overlays = computed(() => {
    const at = this.readout().overlays;
    return this.data().overlays.map((o) => {
      const value = at ? at.get(o.id) : o.points.at(-1)?.value;
      return {
        id: o.id,
        label: o.label,
        color: o.color,
        value: value === undefined ? '–' : this.price(value),
      };
    });
  });

  /** The legend's bar in one sentence, for the keyboard and screen readers. */
  protected readonly legendLabel = computed(() => {
    const b = this.bar();
    if (!b) return null;
    const words = t('{time}: open {open}, high {high}, low {low}, close {close}', {
      time: this.time(b.time),
      open: this.price(b.open),
      high: this.price(b.high),
      low: this.price(b.low),
      close: this.price(b.close),
    });
    const extra = [
      ...(b.volume !== null ? [t('volume {volume}', { volume: this.volume(b.volume) })] : []),
      ...this.overlays().map((o) => `${t(o.label)} ${o.value}`),
    ];
    return extra.length ? `${words}, ${extra.join(', ')}.` : `${words}.`;
  });

  constructor() {
    let destroyed = false;
    let created: PriceChartHandle | null = null;
    inject(DestroyRef).onDestroy(() => {
      destroyed = true;
      created?.destroy();
    });
    this.loadEngine()
      .then((engine) => {
        if (destroyed) return;
        created = engine.createPrice(this.plot().nativeElement, readChartTheme(this.doc));
        created.onCrosshair((r) => this.readout.set(r));
        created.onView((v) => this.view.set(v));
        this.handle.set(created);
      })
      .catch((err: unknown) => {
        console.error('chart engine failed to load', err);
        if (!destroyed) this.failed.set(true);
      });
    afterRenderEffect(() => {
      moneyHidden(); // the price axis masks its labels while money is hidden
      this.handle()?.setData(this.data());
    });
    afterRenderEffect(() => {
      this.theme.resolved();
      this.handle()?.setTheme(readChartTheme(this.doc));
    });
  }

  /** The bar's own move, open to close, signed: the colour is never alone. */
  protected change(bar: Candle): string {
    return bar.open > 0 ? formatPercent(bar.close / bar.open - 1, { signed: true }) : '';
  }

  protected readonly time = (value: string) => formatPoint(value);

  protected price(v: number): string {
    return formatPrice(v, this.data().currency);
  }

  protected volume(v: number): string {
    return formatNumber(v, { compact: true });
  }
}
