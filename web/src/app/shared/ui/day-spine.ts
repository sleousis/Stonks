import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterRenderEffect,
  booleanAttribute,
  inject,
  input,
  signal,
  viewChildren,
} from '@angular/core';

import type { MarketSessionsView } from '../../api/models';
import { exchangeTime, formatTime } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

const DAY_MS = 86_400_000;
/** After-hours trading runs four hours past the close. */
const POST_MS = 4 * 3_600_000;
/** The least air between two labels, in px. */
const LABEL_GAP_PX = 8;
/** How far a label may reach past the ends of the line, in px (inside the spine's margin). */
const LABEL_REACH_PX = 12;
/** Which label stays when two do not fit: the run, then the open, then the close. */
const LABEL_ORDER: readonly SpineMark['kind'][] = ['run', 'open', 'close'];

export interface SpineSegment {
  kind: 'pre' | 'regular' | 'post';
  /** 0..1 across the local day. */
  left: number;
  width: number;
}

export interface SpineMark {
  kind: 'open' | 'close' | 'run';
  at: number;
  label: string;
  /** The same moment in the exchange's zone, for the tooltip (REQ-UX-DS-7). */
  title: string | null;
}

export interface Spine {
  segments: SpineSegment[];
  marks: SpineMark[];
  now: number;
}

/** Where `iso` falls in the local day (the console's time zone), 0..1. */
function dayFraction(iso: string): number {
  const [h, m] = formatTime(iso).split(':').map(Number);
  return Number.isFinite(h) && Number.isFinite(m) ? (h * 60 + m) / 1440 : 0;
}

/** One stretch of the day, split in two when it runs past midnight. */
function stretch(kind: SpineSegment['kind'], start: string, ms: number): SpineSegment[] {
  if (ms <= 0) return [];
  const left = dayFraction(start);
  const width = Math.min(1, ms / DAY_MS);
  if (left + width <= 1) return [{ kind, left, width }];
  return [
    { kind, left, width: 1 - left },
    { kind, left: 0, width: left + width - 1 },
  ];
}

/**
 * The trading day across the user's local 24 hours: pre-market and after
 * hours hatched, regular hours solid, where now is, and the next trading
 * run. On a day without a session it draws the next one's hours.
 */
export function daySpine(
  market: MarketSessionsView,
  now: number,
  runAt: string | null = null,
): Spine {
  const day = market.today ?? market.next;
  const pre = Date.parse(day.pre_open);
  const open = Date.parse(day.open);
  const close = Date.parse(day.close);
  const segments = [
    ...stretch('pre', day.pre_open, open - pre),
    ...stretch('regular', day.open, close - open),
    ...stretch('post', day.close, POST_MS),
  ];
  const marks: SpineMark[] = [
    {
      kind: 'open',
      at: dayFraction(day.open),
      label: t('Open {time}', { time: formatTime(day.open) }),
      title: exchangeTime(day.open, market.time_zone),
    },
    {
      kind: 'close',
      at: dayFraction(day.close),
      label: t('Close {time}', { time: formatTime(day.close) }),
      title: exchangeTime(day.close, market.time_zone),
    },
  ];
  const run = runAt ? Date.parse(runAt) : NaN;
  if (Number.isFinite(run) && run >= now && run - now < DAY_MS) {
    marks.push({
      kind: 'run',
      at: dayFraction(runAt!),
      label: t('Run {time}', { time: formatTime(runAt) }),
      title: exchangeTime(runAt, market.time_zone),
    });
  }
  return { segments, marks, now: dayFraction(new Date(now).toISOString()) };
}

/**
 * Where the labels stand: the middle of each one that fits, in px from the
 * left end. Every label is as wide as its words, so what fits depends on the
 * language, the clock and the window, never on the hours alone. A label near
 * an end moves inward; one that would touch a more important one is left out.
 */
export function placeLabels(
  marks: readonly SpineMark[],
  widths: Readonly<Partial<Record<SpineMark['kind'], number>>>,
  spineWidth: number,
): Partial<Record<SpineMark['kind'], number>> {
  const placed: Partial<Record<SpineMark['kind'], number>> = {};
  if (spineWidth <= 0) return placed;
  const taken: { left: number; right: number }[] = [];
  for (const kind of LABEL_ORDER) {
    const mark = marks.find((m) => m.kind === kind);
    const width = widths[kind] ?? 0;
    if (!mark || width <= 0) continue;
    const half = width / 2;
    const least = half - LABEL_REACH_PX;
    const most = spineWidth + LABEL_REACH_PX - half;
    if (least > most) continue;
    const middle = Math.min(most, Math.max(least, mark.at * spineWidth));
    const box = { left: middle - half - LABEL_GAP_PX, right: middle + half + LABEL_GAP_PX };
    if (taken.some((t) => box.left < t.right - LABEL_GAP_PX && t.left + LABEL_GAP_PX < box.right)) {
      continue;
    }
    placed[kind] = middle;
    taken.push(box);
  }
  return placed;
}

/**
 * The day spine in the session rail (desktop only): a 2px track over the
 * local day, hatched pre and post market, solid green regular hours, a Now
 * cursor and the next run as an outlined diamond. Red while trading is
 * halted. Decorative: the session chip and the run chip say the same in
 * words.
 */
@Component({
  selector: 'app-day-spine',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  host: { 'aria-hidden': 'true', '[class.halted]': 'halted()' },
  template: `
    @let s = spine();
    <span class="line"></span>
    @for (seg of s.segments; track $index) {
      <span
        class="seg"
        [attr.data-kind]="seg.kind"
        [style.left.%]="seg.left * 100"
        [style.width.%]="seg.width * 100"
      ></span>
    }
    @for (m of s.marks; track m.kind) {
      @if (m.kind === 'run') {
        <span class="diamond" [style.left.%]="m.at * 100"></span>
      }
      <!-- Drawn and measured first; only the labels that fit are shown. -->
      <span
        #label
        class="label num"
        [class.shown]="places()[m.kind] !== undefined"
        [attr.data-kind]="m.kind"
        [attr.title]="m.title"
        [style.left.px]="places()[m.kind] ?? 0"
        >{{ m.label }}</span
      >
    }
    <span class="now" [style.left.%]="s.now * 100"
      ><span class="now-label num">{{ 'Now' | t }}</span></span
    >
  `,
  styles: `
    :host {
      position: relative;
      display: block;
      flex: 1 1 auto;
      min-width: 160px;
      height: 34px;
      margin: 0 var(--space-4);
    }
    .line,
    .seg {
      position: absolute;
      top: 15px;
      height: 2px;
      border-radius: 1px;
    }
    .line {
      left: 0;
      right: 0;
      background: var(--chrome-rule);
    }
    .seg[data-kind='regular'] {
      top: 14px;
      height: 4px;
      background: color-mix(in srgb, var(--chrome-up) 70%, transparent);
    }
    .seg[data-kind='pre'],
    .seg[data-kind='post'] {
      top: 13px;
      height: 6px;
      background: repeating-linear-gradient(
        45deg,
        color-mix(in srgb, var(--chrome-muted) 35%, transparent) 0 1px,
        transparent 1px 4px
      );
    }
    :host(.halted) .line,
    :host(.halted) .seg[data-kind='regular'] {
      background: var(--halt);
    }
    .now {
      position: absolute;
      top: 9px;
      width: 1px;
      height: 14px;
      background: var(--chrome-ink);
    }
    .now-label {
      position: absolute;
      bottom: 14px;
      left: 0;
      transform: translateX(-50%);
      color: var(--chrome-ink);
      font-size: var(--text-2xs);
    }
    .diamond {
      position: absolute;
      top: 11.5px;
      width: 9px;
      height: 9px;
      border: 1.5px solid var(--chrome-accent);
      background: var(--chrome);
      transform: translateX(-50%) rotate(45deg);
    }
    /* A contrast theme drops every fill, and this line is made of fills. */
    @media (forced-colors: active) {
      .line,
      .seg[data-kind='regular'],
      .now {
        background: CanvasText;
        forced-color-adjust: none;
      }
      .now-label {
        forced-color-adjust: auto;
      }
    }
    .label {
      position: absolute;
      top: 21px;
      transform: translateX(-50%);
      color: var(--chrome-muted);
      font-size: var(--text-2xs);
      line-height: 1.2;
      white-space: nowrap;
      visibility: hidden;
    }
    .label.shown {
      visibility: visible;
    }
    .label[data-kind='run'] {
      color: var(--chrome-accent);
    }
    /* On the red rail the labels need the halt band's own muted ink. */
    :host(.halted) .label {
      color: var(--on-halt-muted);
    }
  `,
})
export class DaySpine {
  readonly spine = input.required<Spine>();
  readonly halted = input(false, { transform: booleanAttribute });
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly labels = viewChildren<ElementRef<HTMLElement>>('label');
  /** The middle of each label that fits, in px. */
  protected readonly places = signal<Partial<Record<SpineMark['kind'], number>>>({});

  constructor() {
    // The labels too: their width changes with the language and when the web font arrives.
    const resize =
      typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => this.place());
    inject(DestroyRef).onDestroy(() => resize?.disconnect());
    let watched: readonly HTMLElement[] = [];
    afterRenderEffect(() => {
      this.spine();
      const now = [this.host.nativeElement, ...this.labels().map((l) => l.nativeElement)];
      if (now.length !== watched.length || now.some((el, i) => el !== watched[i])) {
        resize?.disconnect();
        now.forEach((el) => resize?.observe(el));
        watched = now;
      }
      this.place();
    });
  }

  private place(): void {
    const widths: Partial<Record<SpineMark['kind'], number>> = {};
    for (const { nativeElement: el } of this.labels()) {
      widths[el.dataset['kind'] as SpineMark['kind']] = el.offsetWidth;
    }
    const next = placeLabels(this.spine().marks, widths, this.host.nativeElement.clientWidth);
    const now = this.places();
    if (LABEL_ORDER.some((kind) => next[kind] !== now[kind])) this.places.set(next);
  }
}
