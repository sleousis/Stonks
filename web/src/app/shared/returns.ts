import type { ReturnFigure } from '../api/models';
import { formatDate, formatPercent } from '../core/format/format';
import { t } from '../core/i18n/translate';

type Covered = Pick<ReturnFigure, 'method' | 'start_day' | 'end_day'> & { annualized?: boolean };

/**
 * What a return is and which days it covers: "TWR, 2 Jan to 2 Jul 2026", with
 * "annualized" only when it is per year (REQ-BOOKS-PNL-10). Every return on
 * the books pages carries it.
 */
export function returnCovers(f: Covered): string {
  const params = { method: f.method, start: formatDate(f.start_day), end: formatDate(f.end_day) };
  return f.annualized
    ? t('{method}, {start} to {end}, annualized', params)
    : t('{method}, {start} to {end}', params);
}

/** "TWR +5.1%", or "MWR +12.0% annualized". */
export function returnFigure(f: ReturnFigure): string {
  const params = { method: f.method, pct: formatPercent(f.value, { signed: true, digits: 1 }) };
  return f.annualized ? t('{method} {pct} annualized', params) : t('{method} {pct}', params);
}

/**
 * The days of the exchange rates behind converted figures, or null when none
 * was needed (REQ-BOOKS-X-12).
 */
export function ratesLine(
  first: string | null | undefined,
  last: string | null | undefined = first,
): string | null {
  if (!first || !last) return null;
  return first === last
    ? t('Exchange rates of {day}.', { day: formatDate(first) })
    : t('Exchange rates from {start} to {end}.', {
        start: formatDate(first),
        end: formatDate(last),
      });
}
