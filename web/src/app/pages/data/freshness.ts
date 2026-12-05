import type { PillTone } from '../../shared/ui/status-pill';

/** How current a (ticker, interval) series is, from the age of its last bar. */
export type Freshness = 'fresh' | 'stale' | 'old';

export interface FreshnessLimits {
  /** At most this many days old: fresh. */
  freshDays: number;
  /** Older than fresh but at most this many days: stale. Beyond: old. */
  staleDays: number;
}

const DAY_MS = 86_400_000;

/**
 * Daily and intraday series allow a long weekend before they count as
 * stale (markets close); weekly bars get about a week and a half.
 */
export function freshnessLimits(interval: string): FreshnessLimits {
  if (interval === '1w') return { freshDays: 10, staleDays: 21 };
  return { freshDays: 4, staleDays: 10 };
}

export function freshnessOf(
  lastBar: string | null | undefined,
  interval: string,
  now: Date = new Date(),
): Freshness {
  const t = lastBar ? Date.parse(lastBar) : NaN;
  if (Number.isNaN(t)) return 'old';
  const ageDays = (now.getTime() - t) / DAY_MS;
  const { freshDays, staleDays } = freshnessLimits(interval);
  if (ageDays <= freshDays) return 'fresh';
  if (ageDays <= staleDays) return 'stale';
  return 'old';
}

export const FRESHNESS_TONE: Record<Freshness, PillTone> = {
  fresh: 'positive',
  stale: 'warn',
  old: 'negative',
};

export const FRESHNESS_LABEL: Record<Freshness, string> = {
  fresh: 'Fresh',
  stale: 'Stale',
  old: 'Old',
};

/** One stored series, as the coverage list sends it. */
export interface SeriesEnd {
  ticker: string;
  interval: string;
  last_bar: string;
}

/**
 * How fresh our daily prices are, in one sentence for the Data page's lead
 * (F63): "All 5 tickers have fresh daily prices, to 2026-12-04." or "3 of 5
 * tickers have fresh daily prices. 2 are behind, the oldest at 2026-11-20."
 * Only daily series count. `total` is how many the server holds, when more
 * than were read. Null when no daily prices are stored.
 */
export function priceFreshnessLine(
  rows: readonly SeriesEnd[],
  total: number = rows.length,
  now: Date = new Date(),
): string | null {
  const daily = rows.filter((r) => r.interval === '1d');
  if (!daily.length) return null;
  const day = (r: SeriesEnd) => r.last_bar.slice(0, 10);
  const fresh = daily.filter((r) => freshnessOf(r.last_bar, r.interval, now) === 'fresh');
  const n = daily.length;
  const tickers = n === 1 ? 'ticker' : 'tickers';
  const part = total > rows.length ? `Of the first ${n} ${tickers}, ` : '';
  if (fresh.length === n) {
    const to = daily.map(day).sort()[0];
    const head = part ? `${part}all have` : n === 1 ? 'The ticker has' : `All ${n} ${tickers} have`;
    return `${head} fresh daily prices, to ${to} at least.`;
  }
  const behind = daily.filter((r) => !fresh.includes(r));
  const oldest = behind.map(day).sort()[0];
  const lead = part ? `${part}${fresh.length}` : `${fresh.length} of ${n} ${tickers}`;
  const verb = fresh.length === 1 ? 'has' : 'have';
  const back = behind.length === 1 ? '1 is behind' : `${behind.length} are behind`;
  return `${lead} ${verb} fresh daily prices. ${back}, the oldest at ${oldest}.`;
}
