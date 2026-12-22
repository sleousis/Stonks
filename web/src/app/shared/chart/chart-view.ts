import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** The part of the time axis on screen, in bar positions (0 is the oldest). */
export interface BarRange {
  from: number;
  to: number;
}

/** What a button does to the view. A drag, a pinch and the axis do the same. */
export type ChartMove = 'in' | 'out' | 'earlier' | 'later' | 'all';

/** Which moves still have somewhere to go. */
export interface ChartViewState {
  canZoomIn: boolean;
  canZoomOut: boolean;
  canGoEarlier: boolean;
  canGoLater: boolean;
}

/** The closest view: fewer bars than this say little. */
export const MIN_BARS = 10;
/** The library draws half a bar of air at each edge. */
const EDGE = 0.75;

/**
 * Where `move` takes the view of a chart with `bars` bars. Zooming in keeps
 * the latest bar in place when it is on screen, else the middle. A step is
 * half a screen. Nothing leaves the data.
 */
export function moveRange(range: BarRange, bars: number, move: ChartMove): BarRange {
  const last = Math.max(0, bars - 1);
  const full = { from: 0, to: last };
  if (move === 'all') return full;
  const width = range.to - range.from;
  if (move === 'earlier' || move === 'later') {
    const step = (move === 'earlier' ? -1 : 1) * Math.max(1, width / 2);
    const from = Math.min(Math.max(0, range.from + step), Math.max(0, last - width));
    return { from, to: Math.min(last, from + width) };
  }
  const next = Math.max(MIN_BARS, move === 'in' ? width / 2 : width * 2);
  if (next >= last) return full;
  const to = range.to >= last - EDGE ? last : (range.from + range.to) / 2 + next / 2;
  const from = Math.max(0, Math.min(to, last) - next);
  return { from, to: from + next };
}

/** What can still move. Null when the chart is too short to zoom at all. */
export function viewState(range: BarRange | null, bars: number): ChartViewState | null {
  const last = bars - 1;
  if (!range || last < MIN_BARS * 2) return null;
  return {
    canZoomIn: range.to - range.from > MIN_BARS + EDGE,
    canZoomOut: range.from > EDGE || range.to < last - EDGE,
    canGoEarlier: range.from > EDGE,
    canGoLater: range.to < last - EDGE,
  };
}

interface MoveButton {
  move: ChartMove;
  label: string;
  can: keyof ChartViewState;
  path: string;
}

const BUTTONS: readonly MoveButton[] = [
  {
    move: 'earlier',
    label: msg('Earlier'),
    can: 'canGoEarlier',
    path: 'M10 3 5 8l5 5',
  },
  { move: 'later', label: msg('Later'), can: 'canGoLater', path: 'm6 3 5 5-5 5' },
  { move: 'out', label: msg('Zoom out'), can: 'canZoomOut', path: 'M3 8h10' },
  { move: 'in', label: msg('Zoom in'), can: 'canZoomIn', path: 'M8 3v10M3 8h10' },
];

/**
 * Buttons for what a drag or a pinch does on a chart, so nobody has to drag
 * (WCAG 2.5.7): step earlier and later, zoom, and show everything again. A
 * button with nowhere to go stays in place, marked disabled, so focus is
 * never lost.
 *
 *   <app-chart-view-buttons [state]="view()" (moved)="move($event)" />
 */
@Component({
  selector: 'app-chart-view-buttons',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (state(); as s) {
      <div class="row" role="group" [attr.aria-label]="'Chart view' | t">
        @for (b of buttons; track b.move) {
          <button
            type="button"
            [attr.aria-label]="b.label | t"
            [title]="b.label | t"
            [attr.aria-disabled]="!s[b.can] || null"
            (click)="press(b.move, s[b.can])"
          >
            <svg viewBox="0 0 16 16" aria-hidden="true" focusable="false">
              <path [attr.d]="b.path" />
            </svg>
          </button>
        }
        <button
          type="button"
          class="all"
          [attr.aria-disabled]="!zoomed() || null"
          (click)="press('all', zoomed())"
        >
          {{ 'Show all' | t }}
        </button>
      </div>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    .row {
      display: flex;
      justify-content: flex-end;
      gap: var(--space-1);
      margin-top: var(--space-1);
    }
    button {
      display: inline-grid;
      place-items: center;
      min-width: 28px;
      min-height: 28px;
      padding: 0;
      border: 0;
      border-radius: var(--r-tag);
      background: none;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-sm);
      cursor: pointer;
    }
    button:hover:not([aria-disabled]) {
      background: var(--hover);
      color: var(--ink);
    }
    button:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: -2px;
    }
    button[aria-disabled] {
      opacity: 0.4;
      cursor: default;
    }
    .all {
      padding-inline: var(--space-2);
    }
    svg {
      width: 16px;
      height: 16px;
      fill: none;
      stroke: currentColor;
      stroke-width: 1.5;
      stroke-linecap: round;
      stroke-linejoin: round;
    }
    @include bp.phone {
      button {
        min-width: var(--touch-min);
        min-height: var(--touch-min);
      }
    }
    @include bp.coarse {
      button {
        min-width: var(--touch-min);
        min-height: var(--touch-min);
      }
    }
    @media print {
      .row {
        display: none;
      }
    }
  `,
})
export class ChartViewButtons {
  /** Null while the chart has nothing to zoom: no buttons. */
  readonly state = input.required<ChartViewState | null>();
  readonly moved = output<ChartMove>();

  protected readonly buttons = BUTTONS;
  protected readonly zoomed = computed(() => this.state()?.canZoomOut ?? false);

  protected press(move: ChartMove, can: boolean): void {
    if (can) this.moved.emit(move);
  }
}
