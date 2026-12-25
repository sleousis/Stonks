import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { TimingView } from '../../api/models';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';

type Part = NonNullable<TimingView['slowest']>;

const PART_WORDS: Readonly<Record<Part, string>> = {
  reading: msg('reading data'),
  scoring: msg('scoring'),
  orders: msg('building orders'),
  filling: msg('filling orders'),
  reporting: msg('working out the figures'),
  other: msg('everything else'),
};
const PARTS = Object.keys(PART_WORDS) as Part[];

/** "7.1 s", "0.04 s", "3 min": a part of a run, exact while it is short. */
export function partSeconds(seconds: number): string {
  if (seconds >= 120) {
    return t('{n} min', { n: formatNumber(seconds / 60, { digits: 1 }) });
  }
  return t('{n} s', { n: formatNumber(seconds, { digits: seconds < 1 ? 2 : 1 }) });
}

/** The parts that took any time worth naming, the slowest first. */
export function timeParts(timing: TimingView): { word: string; seconds: number }[] {
  return PARTS.map((part) => ({ word: t(PART_WORDS[part]), seconds: timing[part] }))
    .filter((p) => p.seconds >= 0.005)
    .sort((a, b) => b.seconds - a.seconds);
}

/**
 * Where a run's time went in one or two sentences, the slowest part named
 * first (REQ-LEAD-SPEED-6). Work on several processes adds up, so it says "of
 * work", never how long the run took. Null for an older run without times.
 */
export function timeSplitText(timing: TimingView | null | undefined): string | null {
  const parts = timing ? timeParts(timing) : [];
  if (!timing || !parts.length) return null;
  const [slowest, ...rest] = parts;
  const head = t('Most time went to {part}: {seconds} of {total} of work.', {
    part: slowest.word,
    seconds: partSeconds(slowest.seconds),
    total: partSeconds(timing.total),
  });
  if (!rest.length) return head;
  const others = rest.map((p) => `${p.word} ${partSeconds(p.seconds)}`).join(', ');
  return `${head} ${t('Then {parts}.', { parts: others })}`;
}

/** {@link timeSplitText} under a backtest's or a lab run's result. */
@Component({
  selector: 'app-time-split-line',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `@if (text(); as line) {
    <p class="muted">{{ line }}</p>
  }`,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    :host(:empty) {
      display: none;
    }
    p {
      max-width: 68ch;
      font-size: var(--text-sm);
      font-variant-numeric: tabular-nums;
    }
  `,
})
export class TimeSplitLine {
  readonly timing = input.required<TimingView | null | undefined>();

  protected readonly text = computed(() => timeSplitText(this.timing()));
}
