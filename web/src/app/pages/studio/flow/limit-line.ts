import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';

import type { LimitRow } from '../../../api/models';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { formatNumber } from '../../../core/format/format';
import { chartPath } from './chart-path';
import { limitChartWords, limitWords, passing } from './value-words';

const W = 320;
const H = 104;
const PAD = 6;
/** The band at the foot that marks the days the condition passes. */
const BAND = 6;

/** A step that reads well: 1, 2 or 5 times a power of ten, near a fiftieth of the range. */
export function niceStep(range: number): number {
  const raw = Math.abs(range) / 50 || 1;
  const power = 10 ** Math.floor(Math.log10(raw));
  const unit = raw / power;
  return (unit < 1.5 ? 1 : unit < 3.5 ? 2 : unit < 7.5 ? 5 : 10) * power;
}

/** The decimals a step needs: 0 for 2, 1 for 0.5, 2 for 0.05. */
function stepDecimals(step: number): number {
  return Math.max(0, Math.min(8, -Math.floor(Math.log10(Math.abs(step) || 1) + 1e-9)));
}

/**
 * A limit with no more decimals than its step: 10, 30.5 or 1.25, never
 * 10.00, so the figure on the line, the buttons and the field read alike.
 */
export function limitFigure(n: number, step: number): string {
  // A limit typed off the step keeps its own decimals, so it is never shown rounded.
  const own = (String(Number(n.toFixed(4))).split('.')[1] ?? '').length;
  return formatNumber(n, { digits: Math.max(stepDecimals(step), own) });
}

/** An end of the scale: both ends as fine as the step, and short from 10,000 on (61.5M). */
function scaleFigure(n: number, step: number): string {
  if (Math.abs(n) >= 10_000) return formatNumber(n, { compact: true });
  return formatNumber(n, { digits: stepDecimals(step), fixed: true });
}

/**
 * The limit of one condition as a line on the chart of what it reads
 * (REQ-FLOW-LIVE-12). Drag the line, or focus it and use the arrow keys
 * (Page Up and Page Down for ten steps). The days the condition passes are
 * marked under the chart, and a sentence says how often that is. A drag is
 * sent once, when it ends, and steps of the keys join into one undo step.
 */
@Component({
  selector: 'app-limit-line',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <figure class="limit">
      <figcaption class="caption">{{ words() }}</figcaption>
      <div class="chart">
        <!-- How far the line can go. The slider says the same range aloud. -->
        <div class="scale" aria-hidden="true">
          @for (figure of scale(); track $index) {
            <span>{{ figure }}</span>
          }
        </div>
        <svg
          class="plot"
          [attr.viewBox]="'0 0 ' + w + ' ' + h"
          preserveAspectRatio="none"
          (pointerdown)="grab($event)"
          (pointermove)="drag($event)"
          (pointerup)="drop($event)"
          (pointercancel)="cancel()"
          aria-hidden="true"
        >
          @for (x of passX(); track $index) {
            <rect
              class="pass"
              [attr.x]="x"
              [attr.y]="h - band"
              [attr.width]="dayW()"
              [attr.height]="band"
            />
          }
          <!-- The side of the line that passes, so the line reads before the words. -->
          <rect class="side" x="0" [attr.y]="side().y" [attr.width]="w" [attr.height]="side().h" />
          <path class="series" [attr.d]="path()" />
          <line class="rule" x1="0" [attr.x2]="w" [attr.y1]="limitY()" [attr.y2]="limitY()" />
        </svg>
        <div
          class="handle"
          role="slider"
          tabindex="0"
          [style.top.%]="(limitY() / h) * 100"
          [attr.aria-label]="'Limit of {what}' | t: { what: reads() }"
          [attr.aria-valuemin]="lo()"
          [attr.aria-valuemax]="hi()"
          [attr.aria-valuenow]="shown()"
          [attr.aria-valuetext]="figureOf(shown())"
          [attr.aria-disabled]="locked() ? 'true' : null"
          (keydown)="key($event)"
        >
          <span class="handle-figure">{{ figureOf(shown()) }}</span>
        </div>
      </div>
      <div class="nudge">
        <button
          type="button"
          class="nudge-btn"
          [disabled]="locked()"
          [attr.aria-label]="'Lower the limit of {what}' | t: { what: reads() }"
          (click)="nudge(-1)"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8h9" /></svg>
        </button>
        <span class="nudge-figure" aria-hidden="true">{{ figureOf(shown()) }}</span>
        <button
          type="button"
          class="nudge-btn"
          [disabled]="locked()"
          [attr.aria-label]="'Raise the limit of {what}' | t: { what: reads() }"
          (click)="nudge(1)"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8h9M8 3.5v9" /></svg>
        </button>
      </div>
      <p class="visually-hidden">{{ inWords() }}</p>
      <p class="say">{{ sentence() }}</p>
      @if (count()) {
        <p class="count" [class.stale]="stale()">{{ count() }}</p>
      }
    </figure>
  `,
  styles: `
    :host {
      display: block;
    }
    .limit {
      position: relative;
      display: grid;
      gap: var(--space-1);
      margin: 0;
    }
    .caption {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .chart {
      position: relative;
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
      column-gap: var(--space-2);
    }
    /* The highest and the lowest value, level with where they are drawn. */
    .scale {
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      min-width: 2ch;
      padding-bottom: 6px;
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-2xs);
      font-variant-numeric: tabular-nums;
      line-height: 1;
      text-align: right;
    }
    .plot {
      display: block;
      width: 100%;
      height: 104px;
      border-bottom: 1px solid var(--rule);
      touch-action: none;
      cursor: ns-resize;
    }
    .series {
      fill: none;
      stroke: var(--ink-2);
      stroke-width: 1.25;
      stroke-linejoin: round;
      vector-effect: non-scaling-stroke;
    }
    .pass {
      fill: var(--ink-2);
      opacity: 0.55;
    }
    .side {
      fill: var(--accent);
      opacity: 0.07;
    }
    .rule {
      stroke: var(--accent);
      stroke-width: 1.5;
      stroke-dasharray: 4 3;
      vector-effect: non-scaling-stroke;
    }
    .handle {
      position: absolute;
      right: 0;
      display: grid;
      place-items: center;
      min-width: 44px;
      min-height: 28px;
      transform: translateY(-50%);
      cursor: ns-resize;
      &:focus-visible {
        outline: none;
        .handle-figure {
          outline: 2px solid var(--accent);
          outline-offset: 2px;
        }
      }
      &[aria-disabled='true'] {
        cursor: default;
      }
    }
    .handle-figure {
      padding: 1px var(--space-1);
      border-radius: var(--radius-sm);
      background: var(--accent);
      color: var(--on-accent);
      font-family: var(--font-mono);
      font-size: var(--text-2xs);
      font-weight: var(--weight-semibold);
      font-variant-numeric: tabular-nums;
    }
    .say {
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .count {
      color: var(--ink);
      font-size: var(--text-xs);
      font-weight: var(--weight-medium);
      transition: color var(--dur-fast) var(--ease-out);
      /* Steps back by colour, so the words keep their contrast. */
      &.stale {
        color: var(--muted);
      }
      @media (prefers-reduced-motion: reduce) {
        transition: none;
      }
    }
    /* A minus and a plus of 44 px, so a phone never needs its keyboard (REQ-FLOW-PHONE-4). */
    .nudge {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3);
    }
    .nudge-btn {
      display: grid;
      place-items: center;
      width: var(--touch-min);
      height: var(--touch-min);
      border: 1px solid var(--rule-control);
      border-radius: var(--radius-sm);
      background: var(--raise);
      color: var(--ink);
      cursor: pointer;
      svg {
        width: 16px;
        height: 16px;
        fill: none;
        stroke: currentColor;
        stroke-width: 1.75;
        stroke-linecap: round;
      }
      &:hover:not(:disabled) {
        background: var(--hover);
      }
      &:focus-visible {
        outline: 2px solid var(--accent);
        outline-offset: 2px;
      }
      &:disabled {
        color: var(--muted);
        cursor: default;
        opacity: 0.5;
      }
    }
    .nudge-figure {
      font-family: var(--font-mono);
      font-weight: var(--weight-semibold);
      font-size: var(--text-md);
      font-variant-numeric: tabular-nums;
    }
    /* The keyboard is open: the chart gives up height, so the rows keep some. */
    :host-context([data-keyboard]) .plot {
      height: 64px;
    }
  `,
})
export class LimitLine {
  readonly row = input.required<LimitRow>();
  /** The values of what the condition reads, one per day shown. */
  readonly chart = input.required<readonly (number | boolean | null)[]>();
  /** What it reads, in words: "RSI (14 days)". */
  readonly reads = input.required<string>();
  /** The limit as the flow holds it now, which may be newer than the values. */
  readonly limit = input<number | null>(null);
  /** The condition is no longer the one this chart was drawn for, so the line cannot move yet. */
  readonly locked = input(false);
  /** A newer count is on its way: this one steps back, and the line still moves. */
  readonly stale = input(false);
  /** One value is one day. On a strategy of other candles the words say candles. */
  readonly daily = input(true);
  /** Candles in a year, for "times a year", or null when it cannot be said. */
  readonly perYear = input<number | null>(252);
  /** How many of the names shown say yes on the day: "Yes for 7 of 20 stocks". */
  readonly count = input('');
  /** A new limit; `final` is false while keys are still being pressed. */
  readonly moved = output<{ limit: number; final: boolean }>();

  protected readonly w = W;
  protected readonly h = H;
  protected readonly band = BAND;
  /** The limit while a drag is under way, before it is sent. */
  private readonly dragging = signal<number | null>(null);
  private readonly current = computed(() => this.limit() ?? this.row().limit);
  protected readonly shown = computed(() => this.dragging() ?? this.current());

  private readonly numbers = computed(() =>
    this.chart().filter((x): x is number => typeof x === 'number'),
  );
  protected readonly lo = computed(() => Math.min(this.current(), ...this.numbers()));
  protected readonly hi = computed(() => Math.max(this.current(), ...this.numbers()));
  private readonly step = computed(() => niceStep(this.hi() - this.lo()));
  /** The top and the foot of the chart, or one figure when every day is the same. */
  protected readonly scale = computed(() => {
    const words = [scaleFigure(this.hi(), this.step()), scaleFigure(this.lo(), this.step())];
    return words[0] === words[1] ? words.slice(0, 1) : words;
  });

  private y(value: number): number {
    const span = this.hi() - this.lo() || 1;
    return PAD + (1 - (value - this.lo()) / span) * (H - BAND - 2 * PAD);
  }

  private value(y: number): number {
    const span = this.hi() - this.lo() || 1;
    const raw = this.lo() + (1 - (y - PAD) / (H - BAND - 2 * PAD)) * span;
    const step = this.step();
    // 7 steps of 0.005 are 0.035, not 0.035000000000000003 in the strategy.
    return Number((Math.round(raw / step) * step).toPrecision(12));
  }

  protected readonly limitY = computed(() => this.y(this.shown()));
  /** Under and at most pass below the line, over and at least above it. */
  protected readonly side = computed(() => {
    const y = this.limitY();
    const below = this.row().op === '<' || this.row().op === '<=';
    return below ? { y, h: Math.max(0, H - BAND - y) } : { y: 0, h: Math.max(0, y) };
  });
  protected readonly dayW = computed(() => W / Math.max(1, this.chart().length));
  protected readonly path = computed(() => {
    const each = W / Math.max(1, this.chart().length - 1);
    return chartPath(
      this.chart(),
      (i) => i * each,
      (v) => this.y(v),
    );
  });
  private readonly passes = computed(() =>
    passing(this.chart(), this.row().op, this.shown(), this.perYear() ?? undefined),
  );
  protected readonly passX = computed(() =>
    this.passes().days.flatMap((p, i) => (p ? [i * this.dayW()] : [])),
  );
  protected readonly words = computed(() =>
    limitWords(this.row(), this.reads(), this.shown(), (n) => this.figureOf(n)),
  );
  protected readonly sentence = computed(() => {
    const p = this.passes();
    const pct = Math.round(p.share * 100);
    if (!this.daily()) return this.candleSentence(pct, p.perYear);
    if (p.perYear === 0)
      return t('True on {pct}% of the days shown, less than once a year.', { pct });
    return p.perYear === 1
      ? t('True on {pct}% of the days shown, about one time a year.', { pct })
      : t('True on {pct}% of the days shown, about {n} times a year.', { pct, n: p.perYear });
  });

  /** What the chart shows, in one sentence for a screen reader (REQ-FLOW-A11Y-3). */
  protected readonly inWords = computed(() =>
    limitChartWords(
      this.row(),
      this.reads(),
      this.chart(),
      { value: this.shown(), words: this.figureOf(this.shown()) },
      this.daily(),
    ),
  );

  private candleSentence(pct: number, n: number): string {
    if (this.perYear() === null) return t('True on {pct}% of the candles shown.', { pct });
    if (n === 0) return t('True on {pct}% of the candles shown, less than once a year.', { pct });
    return n === 1
      ? t('True on {pct}% of the candles shown, about one time a year.', { pct })
      : t('True on {pct}% of the candles shown, about {n} times a year.', { pct, n });
  }

  protected figureOf(n: number): string {
    return limitFigure(n, this.step());
  }

  /** One step down or up, from the minus or the plus. Taps join into one undo step. */
  protected nudge(dir: -1 | 1): void {
    if (this.locked()) return;
    const step = this.step();
    const next = Math.round((this.current() + dir * step) / step) * step;
    this.moved.emit({ limit: Number(next.toPrecision(12)), final: false });
  }

  private fromEvent(event: PointerEvent): number {
    const box = (event.currentTarget as SVGElement).getBoundingClientRect();
    return this.value(((event.clientY - box.top) / (box.height || 1)) * H);
  }

  protected grab(event: PointerEvent): void {
    if (this.locked()) return;
    (event.currentTarget as Element).setPointerCapture?.(event.pointerId);
    this.dragging.set(this.fromEvent(event));
  }

  protected drag(event: PointerEvent): void {
    if (this.dragging() === null) return;
    this.dragging.set(this.fromEvent(event));
  }

  protected drop(event: PointerEvent): void {
    const limit = this.dragging();
    if (limit === null) return;
    (event.currentTarget as Element).releasePointerCapture?.(event.pointerId);
    this.dragging.set(null);
    if (limit !== this.current()) this.moved.emit({ limit, final: true });
  }

  protected cancel(): void {
    this.dragging.set(null);
  }

  protected key(event: KeyboardEvent): void {
    if (this.locked()) return;
    const step = this.step();
    const by: Record<string, number> = {
      ArrowUp: step,
      ArrowRight: step,
      ArrowDown: -step,
      ArrowLeft: -step,
      PageUp: 10 * step,
      PageDown: -10 * step,
    };
    let next: number | null = null;
    if (event.key in by) next = this.current() + by[event.key];
    else if (event.key === 'Home') next = this.lo();
    else if (event.key === 'End') next = this.hi();
    if (next === null) return;
    event.preventDefault();
    const rounded = Math.round(next / step) * step;
    this.moved.emit({ limit: Number(rounded.toPrecision(12)), final: false });
  }
}
