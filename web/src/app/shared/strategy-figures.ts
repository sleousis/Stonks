import type { StrategyFigures } from '../api/models';
import { formatDate } from '../core/format/format';
import { msg, t } from '../core/i18n/translate';

/**
 * How a strategy's figures are labelled, the same on every page
 * (REQ-UX-DATA-5, REQ-STRAT-STATE-4, 5 and 7): where the return was earned,
 * the days it covers, too early to quote, old, or not available.
 */
export type { StrategyFigures };

type MaybeFigures = StrategyFigures | null | undefined;

const SOURCE_WORDS: Readonly<Record<NonNullable<StrategyFigures['source']>, string>> = {
  backtest: msg('Backtest'),
  paper: msg('Paper'),
  live: msg('Live'),
};

const STALE_WORDS: Readonly<Record<NonNullable<StrategyFigures['stale_reason']>, string>> = {
  run_failed: msg('Stale: last run failed'),
  book_failed: msg('Stale: its run failed'),
  halted: msg('Stale: trading stopped'),
  data_missing: msg('Stale: prices missing'),
  no_run: msg('Stale: no run since'),
};

/** The return, Sharpe ratio and the like may be quoted. */
export function quotable(f: MaybeFigures): boolean {
  return !f?.too_early && !f?.unavailable;
}

/** There are words to show in place of a return: too early, or unavailable. */
export function explainsNoReturn(f: MaybeFigures): boolean {
  return !!f && !quotable(f);
}

/** "Aug 1, 2026 to Sep 25, 2026", or the one day; null without any day. */
export function periodWords(from: string | null | undefined, to: string | null | undefined) {
  if (!from || !to) return null;
  return from === to
    ? formatDate(to)
    : t('{from} to {to}', { from: formatDate(from), to: formatDate(to) });
}

/** "Paper, Aug 1, 2026 to Sep 25, 2026": the label every return carries. */
export function figuresLabel(f: MaybeFigures): string | null {
  const period = f ? periodWords(f.first_day, f.as_of) : null;
  return f && period ? `${t(SOURCE_WORDS[f.source ?? 'paper'])}, ${period}` : null;
}

/** "Day 12 of at least 63": shown instead of a return that is too young. */
export function earlyWords(f: MaybeFigures): string | null {
  if (!f?.too_early || f.unavailable) return null;
  return t('Day {n} of at least {m}', { n: f.days ?? 0, m: f.min_days ?? 0 });
}

/** "Stale: last run failed", or null while the figures are current. */
export function staleWords(f: MaybeFigures): string | null {
  if (!f?.stale) return null;
  return f.stale_reason ? t(STALE_WORDS[f.stale_reason]) : t('Stale');
}
