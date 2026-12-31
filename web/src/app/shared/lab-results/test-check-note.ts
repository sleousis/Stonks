import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { TestCheck } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';

type LockboxDoubt = NonNullable<TestCheck['lockbox_doubts']>[number];

/** Why a check of the months kept back proves less. */
export const DOUBTS: Readonly<Record<LockboxDoubt, string>> = {
  list_made_later: msg('Its list of stocks was made after the practice window ended.'),
  list_undated: msg('Nobody knows on which day its list of stocks was made.'),
  months_seen: msg('An earlier test already looked at those months.'),
};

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

/** Was the final check on the months kept back a clean one? (REQ-FLOW-BLOCK-16, REQ-FLOW-MIG-5) */
function lockboxSentences(doubts: readonly LockboxDoubt[]): string[] {
  if (!doubts.length)
    return [t('It read the months kept back for the first time: a clean final check.')];
  return [
    t('It read the months kept back, but it is not a clean final check.'),
    ...doubts.map((d) => t(DOUBTS[d])),
  ];
}

/** The cut window, how its names were chosen and changed data, without the count. */
export function windowSentences(c: TestCheck): string[] {
  const out: string[] = [];
  if (c.asked_end && c.practice_end)
    out.push(
      t(
        'It stopped on {date}, not {asked}. Later months are kept back for the final check of this strategy.',
        { date: c.practice_end, asked: c.asked_end },
      ),
    );
  if (c.names_chosen)
    out.push(
      c.names_chosen_on
        ? t('Its stocks were chosen knowing what happened later. List made on {date}.', {
            date: c.names_chosen_on,
          })
        : t(
            'Its stocks were chosen knowing what happened later. The day of the list is not known.',
          ),
    );
  if (c.lockbox_opened) out.push(...lockboxSentences(c.lockbox_doubts ?? []));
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
      max-width: var(--measure);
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
