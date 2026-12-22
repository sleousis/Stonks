import { humanize } from '../../shared/ui/param-form/param-spec';
import { msg, t } from '../../core/i18n/translate';

/**
 * Trader words for data updates (UX-19, UX-66): the data providers, what an
 * update fetches, and how it ended. Data, Health and Universes all name them
 * through here, so no raw `eodhd`, `prices` or `ok` reaches the screen.
 */
export const SOURCE_LABELS: Readonly<Record<string, string>> = {
  eodhd: 'EODHD',
  yahoo: 'Yahoo Finance',
  defillama: 'DefiLlama',
};

/** "EODHD" for `eodhd`; an unknown provider is humanized. */
export function sourceLabel(id: string | null | undefined): string {
  if (!id) return '';
  // The canned source of a demo install: never "Fake".
  if (id === 'fake') return t('Demo data');
  return SOURCE_LABELS[id] ?? humanize(id);
}

/** Who last wrote a price series: a provider, the live feed, or Stonks itself. */
export function writerLabel(source: string): string {
  if (source === 'stream') return t('Price stream');
  if (source === 'quarantine_release') return t('A price an admin released');
  if (source === 'unknown') return t('Not recorded');
  const [kind, from] = source.split(':');
  if (kind === 'aggregate' && from) {
    return t('Built from stored prices ({interval})', { interval: intervalLabel(from) });
  }
  return sourceLabel(source);
}

/** Exchange codes our data uses, in words. An unknown code shows as it is. */
export const EXCHANGE_LABELS: Readonly<Record<string, string>> = {
  AS: msg('Amsterdam'),
  AT: msg('Athens'),
  BR: msg('Brussels'),
  CC: msg('Crypto'),
  COMM: msg('Commodities'),
  CO: msg('Copenhagen'),
  F: msg('Frankfurt'),
  FOREX: msg('Currencies'),
  HE: msg('Helsinki'),
  INDX: msg('Indices'),
  IR: msg('Dublin'),
  LIS: msg('Lisbon'),
  LSE: msg('London'),
  MC: msg('Madrid'),
  MI: msg('Milan'),
  OL: msg('Oslo'),
  PA: msg('Paris'),
  ST: msg('Stockholm'),
  SW: msg('Swiss'),
  TO: msg('Toronto'),
  VI: msg('Vienna'),
  XETRA: msg('Xetra'),
};

/** "Brussels" for `BR`; `US` and unknown codes as they are. */
export function exchangeLabel(code: string | null | undefined): string {
  if (!code) return '';
  const label = EXCHANGE_LABELS[code.toUpperCase()];
  return label ? t(label) : code;
}

/** A row's kind: funds read "Fund (ETF)", not "Stocks". */
export function instrumentClassLabel(r: {
  asset_class: string | null | undefined;
  security_type?: string | null;
}): string {
  if (r.security_type === 'etf' || r.security_type === 'fund') return t('Fund (ETF)');
  return assetClassLabel(r.asset_class);
}

/** The intervals most people chart, smallest first. */
const COMMON_INTERVALS = ['1m', '5m', '15m', '1h', '1d', '1w', '1mo'];

const INTERVAL_LABELS: Readonly<Record<string, string>> = {
  '1m': msg('1 minute'),
  '5m': msg('5 minutes'),
  '15m': msg('15 minutes'),
  '1h': msg('1 hour'),
  '1d': msg('Daily'),
  '1w': msg('Weekly'),
  '1mo': msg('Monthly'),
};

/** The common intervals the server knows, plus `current` when it is another one. */
export function commonIntervals(codes: readonly string[], current: string): string[] {
  const out = COMMON_INTERVALS.filter((c) => codes.includes(c));
  if (current && !out.includes(current)) out.push(current);
  return out.length ? out : [...codes];
}

/** "Daily" for `1d`; an uncommon code as it is. */
export function intervalLabel(code: string): string {
  const label = INTERVAL_LABELS[code];
  return label ? t(label) : code;
}

export const KIND_LABELS: Readonly<Record<string, string>> = {
  prices: msg('Daily prices'),
  intraday: msg('Intraday bars'),
  fundamentals: msg('Fundamentals'),
  metadata: msg('Company details'),
  macro: msg('Economic data'),
  tvl: msg('DeFi value locked'),
  exchanges: msg('Exchange lists'),
  aggregate: msg('Combined bars'),
  borrow: msg('Borrow rates'),
};

/** "Daily prices" for `prices`; an unknown kind is humanized. */
export function kindLabel(kind: string | null | undefined): string {
  if (!kind) return '';
  const label = KIND_LABELS[kind];
  return label ? t(label) : humanize(kind);
}

/** Asset classes in words: "Stocks", never the lower-case id "equity". */
export const ASSET_CLASS_LABELS: Readonly<Record<string, string>> = {
  equity: msg('Stocks'),
  crypto: msg('Crypto'),
  commodity: msg('Commodities'),
  bond: msg('Bonds'),
};

export function assetClassLabel(cls: string | null | undefined): string {
  if (!cls) return '';
  const label = ASSET_CLASS_LABELS[cls];
  return label ? t(label) : humanize(cls);
}

/** How a data update ended, for status pills. */
export const RUN_STATUS_LABELS: Readonly<Record<string, string>> = {
  running: msg('Running'),
  ok: msg('Done'),
  partial: msg('Partly done'),
  error: msg('Failed'),
  interrupted: msg('Interrupted'),
};

export function runStatusLabel(status: string | null | undefined): string {
  if (!status) return t('Unknown');
  const label = RUN_STATUS_LABELS[status];
  return label ? t(label) : humanize(status);
}

function tickers(n: number): string {
  return n === 1 ? t('{n} ticker', { n }) : t('{n} tickers', { n });
}

/** "Updated 2 tickers.", "Updated 1 ticker. 1 ticker failed." or "Could not update 3 tickers." */
export function updateOutcome(r: {
  tickers_ok?: number | null;
  tickers_failed?: number | null;
}): string {
  const ok = r.tickers_ok ?? 0;
  const failed = r.tickers_failed ?? 0;
  if (!failed) return t('Updated {tickers}.', { tickers: tickers(ok) });
  if (!ok)
    return t('Could not update {tickers}. Check the names, then try again.', {
      tickers: tickers(failed),
    });
  return t('Updated {ok}. {failed} failed.', { ok: tickers(ok), failed: tickers(failed) });
}
