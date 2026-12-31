import type { TestCheck } from '../../api/models';
import { checkSentences, windowSentences } from './test-check-note';

const check = (c: Partial<TestCheck>): TestCheck => ({ n_checks: 1, ...c }) as TestCheck;

describe('what every result says about its check', () => {
  it('says how the names were chosen, with the day when it is known (REQ-FLOW-BLOCK-16)', () => {
    expect(windowSentences(check({ names_chosen: true, names_chosen_on: '2026-12-01' }))).toEqual([
      'Its stocks were chosen knowing what happened later. List made on 2026-12-01.',
    ]);
    expect(windowSentences(check({ names_chosen: true }))[0]).toContain('is not known');
    expect(windowSentences(check({}))).toEqual([]);
  });

  it('says whether a final check was clean, and why not (REQ-FLOW-MIG-5)', () => {
    expect(windowSentences(check({ lockbox_opened: true })).join(' ')).toContain(
      'a clean final check',
    );
    const words = windowSentences(
      check({ lockbox_opened: true, lockbox_doubts: ['list_made_later', 'months_seen'] }),
    ).join(' ');
    expect(words).toContain('not a clean final check');
    expect(words).toContain('made after the practice window ended');
    expect(words).toContain('already looked at those months');
    // Doubts about a check that did not happen are not said beside a result.
    expect(windowSentences(check({ lockbox_doubts: ['list_undated'] }))).toEqual([]);
  });

  it('counts the check last', () => {
    expect(checkSentences(check({ names_chosen: true })).at(-1)).toContain('checked 1 time');
  });
});
