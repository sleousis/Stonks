import { t } from '../../core/i18n/translate';
import type { SuiteChoice } from './lab-requests';

/** More settings to try than this makes a long run (REQ-LAB-UI-8). */
export const LONG_BUDGET = 100;
/** More tickers than this makes a long run (REQ-LAB-UI-8). */
export const LONG_TICKERS = 50;

/** Minutes a run of 20 settings on up to 10 tickers usually takes, per suite. */
const BASE_MINUTES: Record<SuiteChoice, number> = {
  quick: 0.5,
  standard: 1.5,
  promotion: 4,
  custom: 2,
};

export interface LongRunInput {
  suite: SuiteChoice;
  budget: number | null;
  /** How many tickers the run reads (typed, or a universe's member count); null when unknown. */
  tickers: number | null;
}

export interface LongRunHint {
  /** Why it is long, in the form's words: "the Full tests", "more than 100 settings to try". */
  reasons: string[];
  /** A rough length: "about 40 minutes". */
  estimate: string;
}

/**
 * A rough length of a lab run: the suite's usual time, scaled by the
 * settings it tries and the tickers it reads. A guess, said as one.
 */
export function runMinutes(f: LongRunInput): number {
  const budget = Math.max(1, f.budget ?? 20);
  const tickers = Math.max(1, f.tickers ?? 1);
  return BASE_MINUTES[f.suite] * (budget / 20) * Math.max(1, tickers / 10);
}

/** "under a minute", "about 8 minutes", "about 45 minutes", "about 3 hours". */
export function durationWords(minutes: number): string {
  if (minutes < 1) return t('under a minute');
  if (minutes < 10) {
    const n = Math.round(minutes);
    return n === 1 ? t('about a minute') : t('about {n} minutes', { n });
  }
  if (minutes < 60) return t('about {n} minutes', { n: Math.round(minutes / 5) * 5 });
  const hours = Math.round(minutes / 60);
  return hours === 1 ? t('about an hour') : t('about {n} hours', { n: hours });
}

/**
 * Says, before a trader starts it, that a run will be long and roughly how
 * long (REQ-LAB-UI-8): the Full tests, more than 100 settings to try, or
 * more than 50 tickers. Null for an everyday run.
 */
export function longRunHint(f: LongRunInput): LongRunHint | null {
  const reasons: string[] = [];
  if (f.suite === 'promotion') reasons.push(t('the Full tests'));
  if ((f.budget ?? 0) > LONG_BUDGET)
    reasons.push(t('more than {n} settings to try', { n: LONG_BUDGET }));
  if ((f.tickers ?? 0) > LONG_TICKERS)
    reasons.push(t('more than {n} tickers', { n: LONG_TICKERS }));
  if (!reasons.length) return null;
  return { reasons, estimate: durationWords(runMinutes(f)) };
}
