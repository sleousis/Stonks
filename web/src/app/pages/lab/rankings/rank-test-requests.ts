import type { PeriodStatsView, RankTestRequest, RankTestView } from '../../../api/models';
import type { WatchlistView } from '../../../api/models';
import { t } from '../../../core/i18n/translate';
import { type Basket, basketError, basketFields } from '../factors/factor-requests';
import type { FormErrors } from '../lab-requests';

/** Form state, request and reading of a rank test. Pure, so it is easy to test. */

export interface RankTestForm {
  start: string;
  end: string;
  buckets: 5 | 10 | 20;
  /** Trading days between two rebalances. */
  every: number;
}

export function rankTestErrors(
  f: RankTestForm,
  basket: Basket,
  watchlists: readonly WatchlistView[] = [],
): FormErrors {
  const e: FormErrors = {};
  const names = basketError(basket, watchlists);
  if (names) e['basket'] = names;
  if (!f.start) e['start'] = t('Pick a start date.');
  if (!f.end) e['end'] = t('Pick an end date.');
  if (f.start && f.end && f.start >= f.end) e['end'] = t('End must be after start.');
  return e;
}

export function buildRankTest(
  ref: string,
  f: RankTestForm,
  basket: Basket,
  watchlists: readonly WatchlistView[] = [],
): RankTestRequest {
  return {
    factor: ref,
    start: f.start,
    end: f.end,
    n_buckets: f.buckets,
    every_bars: f.every,
    ...basketFields(basket, watchlists),
  };
}

export type Period = PeriodStatsView['period'];

/** One bucket as a person reads it: 1 is the best, whatever end the factor prefers. */
export interface BucketRow {
  /** 1 for the names the ranking puts first. */
  place: number;
  whole: PeriodStatsView | null;
  first: PeriodStatsView | null;
  second: PeriodStatsView | null;
}

export function periodOf(
  stats: readonly PeriodStatsView[] | null | undefined,
  period: Period,
): PeriodStatsView | null {
  return stats?.find((s) => s.period === period) ?? null;
}

/** The buckets, the ranking's best names first. */
export function bucketRows(r: Pick<RankTestView, 'buckets' | 'top_bucket'>): BucketRow[] {
  const all = [...(r.buckets ?? [])].sort((a, b) => a.bucket - b.bucket);
  if (r.top_bucket === all.at(-1)?.bucket) all.reverse();
  return all.map((b, i) => ({
    place: i + 1,
    whole: periodOf(b.periods, 'whole'),
    first: periodOf(b.periods, 'first_half'),
    second: periodOf(b.periods, 'second_half'),
  }));
}

/** Where each bar starts and how long it is, in percent of the row, around a shared zero. */
export function barLayout(
  values: readonly (number | null | undefined)[],
): { offset: number; width: number }[] {
  const known = values.filter((v): v is number => v != null && Number.isFinite(v));
  const low = Math.min(0, ...known);
  const span = Math.max(0, ...known) - low;
  return values.map((v) => {
    if (v == null || !Number.isFinite(v) || span === 0) return { offset: 0, width: 0 };
    return { offset: ((Math.min(0, v) - low) / span) * 100, width: (Math.abs(v) / span) * 100 };
  });
}

export type RankReading = 'both' | 'one' | 'none' | 'unknown';

/**
 * What the test says in one word: the best names beat the whole list in
 * both halves of the window, in one, or in none.
 */
export function reading(r: Pick<RankTestView, 'buckets' | 'top_bucket'>): RankReading {
  const top = bucketRows(r)[0];
  const halves = [top?.first?.excess_universe, top?.second?.excess_universe];
  if (halves.some((v) => v == null)) return 'unknown';
  const wins = halves.filter((v) => (v ?? 0) > 0).length;
  return wins === 2 ? 'both' : wins === 1 ? 'one' : 'none';
}
