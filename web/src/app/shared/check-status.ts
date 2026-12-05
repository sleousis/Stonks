import type { PillTone } from './ui/status-pill';

/**
 * The one status model for check lists (Health, the resume checks, any
 * "n checks" list, F4): a check passed, failed, or has not run. A check that
 * passes only because there is no data yet ("Not run yet", "Not enough data
 * yet") is not a pass: it counts as not run, so "All good" never shows while
 * something was not checked.
 */
export type CheckState = 'passed' | 'failed' | 'not_run';

export interface CheckTally {
  total: number;
  passed: number;
  failed: number;
  notRun: number;
}

/** The pill word and tone for each state. Failed can be toned warn by its urgency. */
export const CHECK_STATE_PILL: Readonly<Record<CheckState, { label: string; tone: PillTone }>> = {
  passed: { label: 'Passed', tone: 'positive' },
  failed: { label: 'Failed', tone: 'negative' },
  not_run: { label: 'Not run yet', tone: 'neutral' },
};

export function tallyChecks(states: Iterable<CheckState>): CheckTally {
  const tally: CheckTally = { total: 0, passed: 0, failed: 0, notRun: 0 };
  for (const s of states) {
    tally.total += 1;
    if (s === 'passed') tally.passed += 1;
    else if (s === 'failed') tally.failed += 1;
    else tally.notRun += 1;
  }
  return tally;
}

/** Every check ran and passed: the only case that may say "All good". */
export function allGood(t: CheckTally): boolean {
  return t.total > 0 && t.passed === t.total;
}

/**
 * The same sentence everywhere: "All 12 checks passed", "2 of 12 checks
 * failed", "10 passed, 2 not run yet", "No checks ran". No full stop, so a
 * heading and a standfirst can both use it.
 */
export function checkSentence(t: CheckTally): string {
  if (t.total === 0) return 'No checks ran';
  const noun = t.total === 1 ? 'check' : 'checks';
  if (t.failed) {
    const extra = t.notRun ? `, ${t.notRun} not run yet` : '';
    return `${t.failed} of ${t.total} ${noun} failed${extra}`;
  }
  if (t.notRun) return `${t.passed} passed, ${t.notRun} not run yet`;
  return t.total === 1 ? 'The check passed' : `All ${t.total} checks passed`;
}

/** The short verdict beside the sentence, with its pill status and tone. */
export function checkVerdict(t: CheckTally): { label: string; status: string; tone: PillTone } {
  if (t.failed) return { label: 'Needs a look', status: 'unhealthy', tone: 'negative' };
  if (allGood(t)) return { label: 'All good', status: 'pass', tone: 'positive' };
  return { label: 'Not all checked', status: 'not_yet', tone: 'neutral' };
}
