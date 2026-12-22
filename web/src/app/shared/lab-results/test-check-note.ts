import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { TestCheck } from '../../api/models';
import { t } from '../../core/i18n/translate';

/** What a result says about its check: the cut window, changed data and the count. */
export function checkSentences(c: TestCheck): string[] {
  const n = c.n_checks ?? 1;
  return [
    ...windowSentences(c),
    n === 1
      ? t('This strategy was checked 1 time so far.')
      : t(
          'This strategy was checked {n} times so far. The more checks, the likelier one is luck.',
          { n },
        ),
  ];
}

/** The cut window and changed data, without the count. */
export function windowSentences(c: TestCheck): string[] {
  const out: string[] = [];
  if (c.asked_end && c.practice_end)
    out.push(
      t(
        'It stopped on {date}, not {asked}. Later months are kept back for the final check of this strategy.',
        { date: c.practice_end, asked: c.asked_end },
      ),
    );
  if (c.data_changed)
    out.push(
      t('Data changed. You ran this same test before, so it does not count as another check.'),
    );
  return out;
}

/**
 * Next to the result of a rule strategy: how often it was checked, and
 * whether its window ended at the practice end (REQ-FLOW-HONEST-2, -7).
 */
@Component({
  selector: 'app-test-check-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<p>{{ text() }}</p>`,
  styles: `
    p {
      margin: 0;
      max-width: 70ch;
      font-size: var(--text-sm);
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
  `,
})
export class TestCheckNote {
  readonly check = input.required<TestCheck>();
  protected readonly text = computed(() => checkSentences(this.check()).join(' '));
}
