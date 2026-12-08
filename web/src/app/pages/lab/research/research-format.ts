import { MISSING, formatNumber } from '../../../core/format/format';
import { t } from '../../../core/i18n/translate';

/** 5400 seconds -> "90 min"; under a minute -> "under 1 min". */
export function minutesText(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return MISSING;
  if (seconds > 0 && seconds < 60) return t('under 1 min');
  return t('{n} min', { n: formatNumber(Math.round(seconds / 60), { digits: 0 }) });
}

/** "12 of 200". */
export function usedOf(used: number, max: number): string {
  return t('{n} of {total}', {
    n: formatNumber(used, { digits: 0 }),
    total: formatNumber(max, { digits: 0 }),
  });
}

/** "the sp500 universe" or "3 tickers: AAA.US, BBB.US, CCC.US". */
export function universeText(universeId: string | null, universe: readonly string[]): string {
  if (universeId) return t('The {id} universe', { id: universeId });
  if (!universe.length) return t('No tickers');
  const n = universe.length;
  const list = universe.join(', ');
  return n === 1 ? t('1 ticker: {list}', { list }) : t('{n} tickers: {list}', { n, list });
}

/** A value from the model's proposed arguments, as short text. */
export function argText(v: unknown): string {
  if (typeof v === 'number') return formatNumber(v);
  if (typeof v === 'string') return v;
  return JSON.stringify(v);
}
