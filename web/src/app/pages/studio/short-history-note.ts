import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { Job } from '../../api/models';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** What a backtest job says about names with too little history, set when it is queued. */
export interface ShortHistory {
  required: number;
  interval: string;
  start: string;
  end: string;
  never: string[];
  n_never: number;
  late: string[];
  n_late: number;
}

/** The job's `short_history` parameter (`stonks.backtest.short_history`), if it has one. */
export function shortHistoryOf(job: Pick<Job, 'params'>): ShortHistory | null {
  const found = job.params?.['short_history'] as Partial<ShortHistory> | undefined;
  return found && typeof found.required === 'number' && found.never && found.late
    ? (found as ShortHistory)
    : null;
}

function named(names: readonly string[], total: number): string {
  const shown = names.join(', ');
  return total > names.length
    ? t('{names} and {n} more', { names: shown, n: total - names.length })
    : shown;
}

/**
 * Said while a test still runs (REQ-STRAT-CAT-16): the names that can never
 * trade in it, and the ones that wait for history inside its window.
 */
@Component({
  selector: 'app-short-history-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <div class="callout" data-tone="warn" role="status">
      @for (line of lines(); track line) {
        <p>{{ line }}</p>
      }
      <p>{{ 'Load older prices, start the test later or use shorter indicators.' | t }}</p>
    </div>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .callout {
      display: grid;
      gap: var(--space-1);
      overflow-wrap: anywhere;
    }
    p {
      margin: 0;
      max-width: 70ch;
    }
  `,
})
export class ShortHistoryNote {
  readonly short = input.required<ShortHistory>();

  protected readonly lines = computed(() => {
    const s = this.short();
    const lines: string[] = [];
    if (s.n_never)
      lines.push(
        t('Too little history to trade at all: {names}. Candles the rules need by {date}: {n}.', {
          names: named(s.never, s.n_never),
          n: s.required,
          date: s.end,
        }),
      );
    if (s.n_late)
      lines.push(
        t('Can trade only later in the test: {names}. Candles the rules need before {date}: {n}.', {
          names: named(s.late, s.n_late),
          n: s.required,
          date: s.start,
        }),
      );
    return lines;
  });
}
