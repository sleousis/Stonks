import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { wordsLocale } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

export interface EquityPoint {
  day: string;
  value: number;
}

/** A day on the axis. `null` is a weekday with no saved value. */
export interface DaySlot {
  day: string;
  value: number | null;
}

const DAY_MS = 86_400_000;

/**
 * The points with one empty slot per weekday that has no saved value between
 * them (a trading run that did not happen, a halt, a holiday). A value is
 * never made up for such a day (REQ-BOOKS-PNL-15). A quiet weekend adds
 * nothing: the line goes from Friday to Monday.
 */
export function daySlots(points: readonly EquityPoint[]): DaySlot[] {
  const out: DaySlot[] = [];
  let last = NaN;
  for (const p of points) {
    const at = Date.parse(`${p.day.slice(0, 10)}T00:00:00Z`);
    for (let d = last + DAY_MS; d < at; d += DAY_MS) {
      const weekday = new Date(d).getUTCDay();
      if (weekday !== 0 && weekday !== 6)
        out.push({ day: new Date(d).toISOString().slice(0, 10), value: null });
    }
    out.push(p);
    last = at;
  }
  return out;
}

export interface CurvePart {
  line: string;
  /** The same stretch closed down to the bottom of the box. */
  area: string;
}

/**
 * The curve in a `w` by `h` box, one part per stretch of days in a row with a
 * value, so the line breaks where days are missing. A day on its own is a
 * zero-length stroke, which round caps draw as a dot.
 */
export function curveParts(
  slots: readonly DaySlot[],
  w: number,
  h: number,
  pad: number,
): CurvePart[] {
  const values = slots.flatMap((s) => (s.value === null ? [] : [s.value]));
  if (values.length < 2) return [];
  const min = Math.min(...values);
  const span = Math.max(...values) - min || 1;
  const step = w / (slots.length - 1);
  const parts: CurvePart[] = [];
  let run: { x: string; y: string }[] = [];
  const close = () => {
    if (!run.length) return;
    const points = run.length > 1 ? run : [run[0], run[0]];
    const line = `M${points.map((p) => `${p.x} ${p.y}`).join(' L')}`;
    parts.push({ line, area: `${line} L${points.at(-1)!.x} ${h} L${points[0].x} ${h} Z` });
    run = [];
  };
  slots.forEach((s, i) => {
    if (s.value === null) close();
    else
      run.push({
        x: (i * step).toFixed(2),
        y: (pad + (h - 2 * pad) * (1 - (s.value - min) / span)).toFixed(2),
      });
  });
  close();
  return parts;
}

const W = 1000;
const H = 220;
const PAD = 12;
const TICKS = 5;
let nextFillId = 0;

/** "11 Sep" in the console's language, for the axis under the curve. */
export function axisDay(day: string): string {
  const d = new Date(`${day}T12:00:00Z`);
  return Number.isNaN(d.getTime())
    ? day
    : new Intl.DateTimeFormat(wordsLocale(), { day: 'numeric', month: 'short', timeZone: 'UTC' })
        .format(d)
        .replace('.', '');
}

/** Up to `count` evenly spaced indexes across `n` points, first and last included. */
export function tickIndexes(n: number, count = TICKS): number[] {
  if (n <= 0) return [];
  if (n <= count) return [...Array(n).keys()];
  return [...Array(count).keys()].map((i) => Math.round((i * (n - 1)) / (count - 1)));
}

/**
 * The portfolio's value as an area: a 1.75px line in the accent (brass for
 * a live portfolio) over a soft fill, dotted gridlines, a dot on the last
 * day and mono dates under it. No y axis line. The figure above already says
 * the value, and `summary` says the move for screen readers. The line breaks
 * on weekdays with no saved value, and a note under it says so.
 */
@Component({
  selector: 'app-equity-area',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class.live]': 'live()' },
  template: `
    <figure>
      <div class="plot" role="img" [attr.aria-label]="summary() | t">
        <svg [attr.viewBox]="'0 0 ' + w + ' ' + h" preserveAspectRatio="none" focusable="false">
          <defs>
            <linearGradient [attr.id]="fillId" x1="0" y1="0" x2="0" y2="1">
              <stop class="stop-top" offset="0" />
              <stop class="stop-end" offset="1" />
            </linearGradient>
          </defs>
          @for (y of grid; track y) {
            <line class="grid" x1="0" [attr.y1]="y" [attr.x2]="w" [attr.y2]="y" />
          }
          @for (part of parts(); track $index) {
            <path class="fill" [attr.d]="part.area" [attr.fill]="'url(#' + fillId + ')'" />
            <path class="line" [attr.d]="part.line" vector-effect="non-scaling-stroke" />
          }
        </svg>
        @if (lastY() !== null) {
          <span class="dot" [style.top.%]="lastY()" aria-hidden="true"></span>
        }
      </div>
      <figcaption class="axis num" aria-hidden="true">
        @for (t of ticks(); track t.key) {
          <span [style.left.%]="t.left" [attr.data-edge]="t.edge">{{ t.label }}</span>
        }
      </figcaption>
    </figure>
    @if (parts().length > 1) {
      <p class="gap-note">{{ 'Days with no saved value are left blank.' | t }}</p>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
      --curve: var(--accent);
    }
    :host(.live) {
      --curve: var(--brass-fill);
    }
    figure {
      margin: 0;
    }
    .plot {
      position: relative;
      height: 220px;
    }
    svg {
      display: block;
      width: 100%;
      height: 100%;
      overflow: visible;
    }
    .grid {
      stroke: var(--rule);
      stroke-width: 1;
      stroke-dasharray: 2 4;
      vector-effect: non-scaling-stroke;
    }
    /* The area fades from 16% of the curve's colour at the top to nothing. */
    .stop-top {
      stop-color: var(--curve);
      stop-opacity: 0.16;
    }
    .stop-end {
      stop-color: var(--curve);
      stop-opacity: 0;
    }
    .line {
      fill: none;
      stroke: var(--curve);
      stroke-width: 1.75;
      stroke-linejoin: round;
      stroke-linecap: round;
    }
    .gap-note {
      margin: var(--space-1) 0 0;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .dot {
      position: absolute;
      right: -4px;
      width: 8px;
      height: 8px;
      margin-top: -4px;
      border-radius: 50%;
      background: var(--curve);
      box-shadow: 0 0 0 2px var(--bg);
    }
    .axis {
      position: relative;
      height: 16px;
      margin-top: var(--space-2);
      color: var(--muted);
      font-size: var(--text-2xs);
    }
    .axis span {
      position: absolute;
      top: 0;
      transform: translateX(-50%);
      white-space: nowrap;
    }
    .axis span[data-edge='start'] {
      transform: none;
    }
    .axis span[data-edge='end'] {
      transform: translateX(-100%);
    }
    @media (max-width: 767.98px) {
      .plot {
        height: 160px;
      }
      .axis span:nth-child(even) {
        display: none;
      }
    }
  `,
})
export class EquityArea {
  readonly points = input.required<readonly EquityPoint[]>();
  readonly live = input(false);
  /** What the curve shows, in one sentence, for screen readers. */
  readonly summary = input.required<string>();

  /** The gradient's id, unique per chart so two on one page do not clash. */
  protected readonly fillId = `eqfill-${nextFillId++}`;
  protected readonly w = W;
  protected readonly h = H;
  protected readonly grid = [PAD, H / 2, H - PAD];

  private readonly values = computed(() => this.points().map((p) => p.value));
  private readonly slots = computed(() => daySlots(this.points()));
  protected readonly parts = computed(() => curveParts(this.slots(), W, H, PAD));

  /** Where the last point sits, as a share of the height. */
  protected readonly lastY = computed(() => {
    const v = this.values();
    if (v.length < 2) return null;
    const min = Math.min(...v);
    const span = Math.max(...v) - min || 1;
    const y = PAD + (H - 2 * PAD) * (1 - (v.at(-1)! - min) / span);
    return (y / H) * 100;
  });

  protected readonly ticks = computed(() => {
    const pts = this.slots();
    const idx = tickIndexes(pts.length);
    return idx.map((i, n) => ({
      key: pts[i].day,
      label: axisDay(pts[i].day),
      left: pts.length > 1 ? (i / (pts.length - 1)) * 100 : 0,
      edge: n === 0 ? 'start' : n === idx.length - 1 ? 'end' : null,
    }));
  });
}
