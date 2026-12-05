import { allGood, checkSentence, checkVerdict, tallyChecks } from './check-status';

describe('check status model (F4)', () => {
  it('counts passed, failed and not run', () => {
    expect(tallyChecks(['passed', 'failed', 'not_run', 'passed'])).toEqual({
      total: 4,
      passed: 2,
      failed: 1,
      notRun: 1,
    });
  });

  it('says All good only when every check ran and passed', () => {
    const all = tallyChecks(Array(12).fill('passed'));
    expect(checkSentence(all)).toBe('All 12 checks passed');
    expect(allGood(all)).toBe(true);
    expect(checkVerdict(all).label).toBe('All good');

    const idle = tallyChecks([...Array(10).fill('passed'), 'not_run', 'not_run']);
    expect(checkSentence(idle)).toBe('10 passed, 2 not run yet');
    expect(allGood(idle)).toBe(false);
    expect(checkVerdict(idle)).toEqual({
      label: 'Not all checked',
      status: 'not_yet',
      tone: 'neutral',
    });
  });

  it('leads with failures and still names what did not run', () => {
    const t = tallyChecks(['failed', 'passed', 'not_run']);
    expect(checkSentence(t)).toBe('1 of 3 checks failed, 1 not run yet');
    expect(checkVerdict(t).label).toBe('Needs a look');
    expect(checkSentence(tallyChecks(['failed']))).toBe('1 of 1 check failed');
  });

  it('never claims a pass with no checks', () => {
    const none = tallyChecks([]);
    expect(checkSentence(none)).toBe('No checks ran');
    expect(allGood(none)).toBe(false);
    expect(checkSentence(tallyChecks(['passed']))).toBe('The check passed');
  });
});
