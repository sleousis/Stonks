import type { BenchRowView, FactorBenchRequest, WatchlistView } from '../../../../api/models';
import { msg, t } from '../../../../core/i18n/translate';
import type { PillTone } from '../../../../shared/ui/status-pill';
import type { FormErrors } from '../../lab-requests';
import { type Basket, basketError, basketFields, familyName } from '../factor-requests';

/** Form state, request and wording of a factor comparison. Pure, so it is easy to test. */

/** Sets picked when the page opens: known ideas, without the big research set. */
export const DEFAULT_SETS: readonly string[] = ['classic', 'published', 'setups'];

/** The look-aheads scored in trading days. One of them is tested. */
export const HORIZONS = [1, 5, 21, 63] as const;

/** The server scores no fewer names than this. */
export const MIN_NAMES = 10;

/** The most of your own formulas in one comparison. */
export const MAX_OWN = 20;

export interface BenchForm {
  sets: readonly string[];
  /** Formulas or factor ids of your own, one to a line. */
  own: string;
  start: string;
  end: string;
  /** The look-ahead that is tested, in trading days. */
  horizon: number;
}

export function ownLines(text: string): string[] {
  const lines = text
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean);
  return [...new Set(lines)];
}

export function benchErrors(
  f: BenchForm,
  basket: Basket,
  watchlists: readonly WatchlistView[] = [],
): FormErrors {
  const e: FormErrors = {};
  const own = ownLines(f.own);
  if (!f.sets.length && !own.length) e['sets'] = t('Pick at least one set of factors.');
  if (own.length > MAX_OWN) e['own'] = t('At most {n} formulas.', { n: MAX_OWN });
  const names = basketError(basket, watchlists);
  if (names) e['basket'] = names;
  else {
    const listed = basketFields(basket, watchlists).universe;
    if (listed && listed.length < MIN_NAMES)
      e['basket'] = t('Add at least {n} tickers. Fewer cannot tell skill from luck.', {
        n: MIN_NAMES,
      });
  }
  if (!f.start) e['start'] = t('Pick a start date.');
  if (!f.end) e['end'] = t('Pick an end date.');
  if (f.start && f.end && f.start >= f.end) e['end'] = t('End must be after start.');
  return e;
}

export function buildBench(
  f: BenchForm,
  basket: Basket,
  watchlists: readonly WatchlistView[] = [],
): FactorBenchRequest {
  return {
    factors: [...f.sets, ...ownLines(f.own)].join(', '),
    start: f.start,
    end: f.end,
    horizon: f.horizon,
    horizons: [...HORIZONS],
    ...basketFields(basket, watchlists),
  };
}

const SETS: Readonly<Record<string, string>> = {
  classic: msg('Well-known signals'),
  published: msg('From published studies'),
  setups: msg('Chart setups'),
  fundamentals: msg('Company accounts'),
  screen: msg('Screener figures'),
  estimates: msg('Analyst estimates'),
  filings: msg('Company filings'),
  alpha158: msg('Large research set'),
};

export function setName(name: string): string {
  return SETS[name] ? t(SETS[name]) : familyName(name);
}

/** What a comparison was on: "Well-known signals, Chart setups", or a formula as written. */
export function benchTitle(factors: string): string {
  // A saved ranking travels written out whole, which is no title.
  if (factors.includes('{')) return t('Factors with a ranking of yours');
  const parts = factors.split(/,\s*(?![^(]*\))/).filter(Boolean);
  return parts.map((p) => (SETS[p] ? setName(p) : p)).join(', ') || t('Factors');
}

/** How far ahead, in words: 21 trading days read "1 month". */
export function aheadText(bars: number): string {
  switch (bars) {
    case 1:
      return t('1 day');
    case 5:
      return t('1 week');
    case 21:
      return t('1 month');
    case 63:
      return t('3 months');
    default:
      return t('{n} trading days', { n: bars });
  }
}

export type BenchLabel = BenchRowView['label'];

/** What the test says about a factor. Worked first: the order of the table. */
export const LABELS: Readonly<Record<BenchLabel, { word: string; tone: PillTone; rank: number }>> =
  {
    alive: { word: msg('Worked'), tone: 'positive', rank: 0 },
    reversed: { word: msg('Worked backwards'), tone: 'info', rank: 1 },
    dead: { word: msg('No sign it works'), tone: 'neutral', rank: 2 },
    'n/a': { word: msg('No score'), tone: 'neutral', rank: 3 },
  };

/** Worked first, then backwards, no sign and no score. The best score leads each. */
export function benchOrder(rows: readonly BenchRowView[]): BenchRowView[] {
  const size = (r: BenchRowView) =>
    r.score == null ? -Infinity : r.label === 'reversed' ? -r.score : r.score;
  return [...rows].sort(
    (a, b) => LABELS[a.label].rank - LABELS[b.label].rank || size(b) - size(a) || 0,
  );
}

/** Every year any factor has a score for, oldest first. */
export function benchYears(rows: readonly BenchRowView[]): number[] {
  return [...new Set(rows.flatMap((r) => (r.years ?? []).map((y) => y.year)))].sort(
    (a, b) => a - b,
  );
}
