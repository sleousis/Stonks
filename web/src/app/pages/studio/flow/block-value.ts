import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { BlockValue } from '../../../api/models';
import { chartPath } from './chart-path';
import { chartWords, countText, valueText } from './value-words';

const W = 64;
const H = 16;

/**
 * What one block says on the day shown, in mono figures (REQ-FLOW-LIVE-1):
 * a number, Yes or No with how many of the names shown say yes, or the
 * reason there is no value. With `trace` a small line of the days before
 * stands beside a number, and a row of marks beside a yes or no. Muted while
 * a newer answer is on its way (REQ-FLOW-LIVE-2).
 */
@Component({
  selector: 'app-block-value',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    '[class.stale]': 'stale()',
    '[class.empty]': '!text()',
    '[class.short]': '!showCount()',
    '[attr.data-kind]': 'value()?.kind ?? null',
    '[attr.data-reason]': 'value()?.reason ?? (value()?.not_used ? "not_used" : null)',
  },
  template: `
    @if (text(); as words) {
      <span class="said">{{ words }}</span>
      @if (inWords(); as sentence) {
        <span class="visually-hidden">{{ sentence }}</span>
      }
      @if (trace() && line(); as path) {
        <svg class="trace" [attr.viewBox]="'0 0 ' + w + ' ' + h" aria-hidden="true">
          <path [attr.d]="path" />
        </svg>
      }
      @if (trace() && ticks().length) {
        <svg class="ticks" [attr.viewBox]="'0 0 ' + w + ' ' + h" aria-hidden="true">
          <!-- The whole window as a track, so a few yes days read as days in it. -->
          <rect class="track" x="0" y="13" [attr.width]="w" height="1" />
          @for (x of ticks(); track $index) {
            <rect [attr.x]="x" y="3" [attr.width]="tickW()" height="10" />
          }
        </svg>
      }
      @if (showCount() && count(); as c) {
        <span class="count">{{ c }}</span>
      }
    }
  `,
  styles: `
    :host {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 2px var(--space-2);
      min-width: 0;
      color: var(--ink);
      transition: color var(--dur-fast) var(--ease-out);
    }
    :host(.empty) {
      display: none;
    }
    /* Old values step back by colour, never by opacity: the words keep their
       contrast while a newer answer is on its way. */
    :host(.stale) {
      color: var(--muted);
    }
    :host(.stale) .trace path {
      stroke: var(--muted);
    }
    :host(.stale) .ticks rect:not(.track) {
      fill: var(--muted);
    }
    /* Words in the body face, a number in Martian Mono (the Mono Figure Rule). */
    .said {
      font-size: var(--text-xs);
      font-weight: var(--weight-semibold);
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
    :host([data-kind='number']) .said {
      font-family: var(--font-mono);
    }
    :host([data-reason]) .said {
      /* A reason is a sentence: it wraps, so no phone page grows wider. */
      font-family: inherit;
      font-weight: var(--weight-medium);
      white-space: normal;
      color: var(--muted);
    }
    /* On the map a reason has one line, so it never covers the sentence. */
    :host(.short[data-reason]) .said {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .trace,
    .ticks {
      flex: none;
      width: 64px;
      height: 16px;
      overflow: visible;
    }
    .trace path {
      fill: none;
      stroke: var(--ink-2);
      stroke-width: 1.25;
      stroke-linejoin: round;
      vector-effect: non-scaling-stroke;
    }
    .ticks rect {
      fill: var(--ink-2);
    }
    .ticks .track {
      fill: var(--rule-control);
    }
    .count {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    @media (prefers-reduced-motion: reduce) {
      :host {
        transition: none;
      }
    }
  `,
})
export class BlockValueMark {
  readonly value = input<BlockValue | undefined>(undefined);
  readonly stale = input(false);
  /** Draw the days before the one shown. */
  readonly trace = input(false);
  /** Say how many of the names shown say yes (left out on the map, where room is short). */
  readonly showCount = input(true);

  protected readonly w = W;
  protected readonly h = H;
  protected readonly text = computed(() => valueText(this.value()));
  protected readonly count = computed(() => countText(this.value()));

  protected readonly line = computed(() => {
    const v = this.value();
    if (v?.kind !== 'number' || v.reason) return '';
    const chart = (v.chart ?? []).slice(-W);
    const nums = chart.filter((x): x is number => typeof x === 'number');
    if (nums.length < 2) return '';
    const lo = Math.min(...nums);
    const hi = Math.max(...nums);
    const span = hi - lo || 1;
    const step = W / Math.max(1, chart.length - 1);
    return chartPath(
      chart,
      (i) => i * step,
      (v) => H - 1 - ((v - lo) / span) * (H - 2),
    );
  });

  /** The small chart in one sentence, for a screen reader (REQ-FLOW-A11Y-3). */
  protected readonly inWords = computed(() => {
    const v = this.value();
    if (!this.trace() || !v || (!this.line() && !this.ticks().length)) return '';
    return chartWords((v.chart ?? []).slice(-W), v.kind);
  });

  /** One mark per day the yes or no was yes, over the last days shown. */
  protected readonly tickW = computed(() => {
    const n = Math.min(W, this.value()?.chart?.length ?? 0);
    return n ? Math.max(0.75, W / n - 0.5) : 0;
  });
  protected readonly ticks = computed(() => {
    const v = this.value();
    if (v?.kind !== 'yes_no' || v.reason) return [];
    const chart = (v.chart ?? []).slice(-W);
    const each = W / Math.max(1, chart.length);
    return chart.flatMap((x, i) => (x === true ? [i * each] : []));
  });
}
