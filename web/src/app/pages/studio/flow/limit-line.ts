import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';

import type { LimitRow } from '../../../api/models';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { figure, limitWords, passing } from './value-words';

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
          <polyline class="series" [attr.points]="points()" />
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
      <p class="say">{{ sentence() }}</p>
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
      font-family: var(--font-figure);
      font-size: var(--text-2xs);
      font-variant-numeric: tabular-nums;
    }
    .say {
      color: var(--ink-2);
      font-size: var(--text-xs);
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
  /** The values are older than the flow, so the line cannot move yet. */
  readonly locked = input(false);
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

  private y(value: number): number {
    const span = this.hi() - this.lo() || 1;
    return PAD + (1 - (value - this.lo()) / span) * (H - BAND - 2 * PAD);
  }

  private value(y: number): number {
    const span = this.hi() - this.lo() || 1;
    const raw = this.lo() + (1 - (y - PAD) / (H - BAND - 2 * PAD)) * span;
    const step = this.step();
    return Math.round(raw / step) * step;
  }

  protected readonly limitY = computed(() => this.y(this.shown()));
  protected readonly dayW = computed(() => W / Math.max(1, this.chart().length));
  protected readonly points = computed(() => {
    const each = W / Math.max(1, this.chart().length - 1);
    return this.chart()
      .map((x, i) =>
        typeof x === 'number' ? `${(i * each).toFixed(1)},${this.y(x).toFixed(1)}` : null,
      )
      .filter(Boolean)
      .join(' ');
  });
  private readonly passes = computed(() => passing(this.chart(), this.row().op, this.shown()));
  protected readonly passX = computed(() =>
    this.passes().days.flatMap((p, i) => (p ? [i * this.dayW()] : [])),
  );
  protected readonly words = computed(() => limitWords(this.row(), this.reads(), this.shown()));
  protected readonly sentence = computed(() => {
    const p = this.passes();
    const pct = Math.round(p.share * 100);
    if (p.perYear === 0)
      return t('True on {pct}% of the days shown, less than once a year.', { pct });
    return p.perYear === 1
      ? t('True on {pct}% of the days shown, about one time a year.', { pct })
      : t('True on {pct}% of the days shown, about {n} times a year.', { pct, n: p.perYear });
  });

  protected figureOf(n: number): string {
    return figure(n);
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
