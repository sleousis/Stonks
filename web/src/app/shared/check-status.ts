import { msg, t } from '../core/i18n/translate';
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
  passed: { label: msg('Passed'), tone: 'positive' },
  failed: { label: msg('Failed'), tone: 'negative' },
  not_run: { label: msg('Not run yet'), tone: 'neutral' },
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
export function checkSentence(tally: CheckTally): string {
  if (tally.total === 0) return t('No checks ran');
  if (tally.failed) {
    const values = { failed: tally.failed, total: tally.total, notRun: tally.notRun };
    if (tally.notRun) {
      return tally.total === 1
        ? t('{failed} of {total} check failed, {notRun} not run yet', values)
        : t('{failed} of {total} checks failed, {notRun} not run yet', values);
    }
    return tally.total === 1
      ? t('{failed} of {total} check failed', values)
      : t('{failed} of {total} checks failed', values);
  }
  if (tally.notRun) {
    return t('{passed} passed, {notRun} not run yet', {
      passed: tally.passed,
      notRun: tally.notRun,
    });
  }
  return tally.total === 1
    ? t('The check passed')
    : t('All {total} checks passed', { total: tally.total });
}

/** The short verdict beside the sentence, with its pill status and tone. */
export function checkVerdict(tally: CheckTally): { label: string; status: string; tone: PillTone } {
  if (tally.failed) return { label: t('Needs a look'), status: 'unhealthy', tone: 'negative' };
  if (allGood(tally)) return { label: t('All good'), status: 'pass', tone: 'positive' };
  return { label: t('Not all checked'), status: 'not_yet', tone: 'neutral' };
}
