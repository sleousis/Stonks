import type { CoverageRow, PriceFreshness } from '../../api/models';
import { formatAgo } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import type { PillTone } from '../../shared/ui/status-pill';

/**
 * How current a series is. The server decides, by the sessions of the
 * ticker's own exchange (REQ-DATA-FRESH-4). Nothing here counts days.
 */
export type Freshness = CoverageRow['freshness'];

export const FRESHNESS_TONE: Record<Freshness, PillTone> = {
  fresh: 'positive',
  stale: 'warn',
  old: 'negative',
};

export const FRESHNESS_LABEL: Record<Freshness, string> = {
  fresh: msg('Fresh'),
  stale: msg('Stale'),
  old: msg('Old'),
};

/** The server counts missed days about this far back. Past it the age says more. */
const COUNTED_DAYS = 60;

/**
 * Why a series is not fresh: "3 trading days behind", or the age of its last
 * price when that is long ago or no calendar knows the exchange. Empty for a
 * fresh one.
 */
export function behindText(
  r: Pick<CoverageRow, 'freshness' | 'missed_sessions' | 'last_bar'>,
): string {
  if (r.freshness === 'fresh') return '';
  const n = r.missed_sessions;
  if (!n || n > COUNTED_DAYS) return t('Last price {ago}', { ago: formatAgo(r.last_bar) });
  return n === 1 ? t('1 trading day behind') : t('{n} trading days behind', { n });
}

/**
 * How fresh our daily prices are, in one sentence for the Data page's lead
 * (F63): "All 5 tickers have fresh daily prices, to 2026-12-04 at least." or
 * "3 of 5 tickers have fresh daily prices. 2 are behind, the oldest at
 * 2026-11-20." Null when no ticker that still trades has daily prices.
 */
export function priceFreshnessLine(p: PriceFreshness): string | null {
  const { tickers: n, fresh, behind } = p;
  if (!n) return null;
  if (!behind) {
    const to = p.fresh_to ?? '';
    return n === 1
      ? t('The ticker has fresh daily prices, to {to} at least.', { to })
      : t('All {n} tickers have fresh daily prices, to {to} at least.', { n, to });
  }
  const lead =
    fresh === 1
      ? t('{fresh} of {n} tickers has fresh daily prices.', { n, fresh })
      : n === 1
        ? t('{fresh} of {n} ticker has fresh daily prices.', { n, fresh })
        : t('{fresh} of {n} tickers have fresh daily prices.', { n, fresh });
  const oldest = p.oldest ?? '';
  const back =
    behind === 1
      ? t('1 is behind, the oldest at {oldest}.', { oldest })
      : t('{count} are behind, the oldest at {oldest}.', { count: behind, oldest });
  return `${lead} ${back}`;
}
