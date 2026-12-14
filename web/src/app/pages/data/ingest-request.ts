import type { IngestRequest } from '../../api/models';
import { KIND_LABELS, kindLabel, sourceLabel } from './data-labels';
import { t } from '../../core/i18n/translate';

export type IngestKind = IngestRequest['kind'];
/**
 * A source id from GET /api/sources. Kept as a string: the server lists its
 * sources at runtime, and the generated union can lag behind it.
 */
export type IngestSource = string;

const FORM_KINDS: readonly IngestKind[] = ['prices', 'intraday', 'fundamentals', 'metadata'];

/** The kinds the Update data form offers, in trader words. */
export const INGEST_KINDS: readonly { value: IngestKind; label: string }[] = FORM_KINDS.map(
  (value) => ({ value, label: KIND_LABELS[value] }),
);

/** Raw form state: every field a string, as the inputs hold it. */
export interface IngestFormValue {
  source: IngestSource;
  kind: IngestKind;
  tickers: string;
  exchange: string;
  since: string;
  until: string;
  interval: string;
}

export const EMPTY_INGEST_FORM: IngestFormValue = {
  source: 'eodhd',
  kind: 'prices',
  tickers: '',
  exchange: '',
  since: '',
  until: '',
  interval: '',
};

/** "aapl.us, msft.us" (commas, spaces or new lines) -> ['AAPL.US', 'MSFT.US'], de-duplicated. */
export function parseTickers(text: string): string[] {
  const seen = new Set<string>();
  for (const part of text.split(/[\s,;]+/)) {
    const t = part.trim().toUpperCase();
    if (t) seen.add(t);
  }
  return [...seen];
}

/**
 * The request body, with only the fields that apply: `exchange` for prices,
 * `interval` for intraday, dates only when set.
 */
export function buildIngestRequest(v: IngestFormValue): IngestRequest {
  const request: IngestRequest = {
    source: v.source as IngestRequest['source'],
    kind: v.kind,
    tickers: parseTickers(v.tickers),
  };
  const exchange = v.exchange.trim().toUpperCase();
  if (exchange && v.kind === 'prices') request.exchange = exchange;
  if (v.since) request.since = v.since;
  if (v.until) request.until = v.until;
  if (v.kind === 'intraday' && v.interval) request.interval = v.interval;
  return request;
}

/** The API's own validation rules, checked before asking to confirm. */
export function ingestProblems(v: IngestFormValue): string[] {
  const problems: string[] = [];
  const request = buildIngestRequest(v);
  if (request.tickers?.length === 0 && !request.exchange) {
    problems.push(
      v.kind === 'prices'
        ? t('Enter at least one ticker, or an exchange.')
        : t('Enter at least one ticker.'),
    );
  }
  if (v.kind === 'intraday' && !v.interval)
    problems.push(t('Choose an interval for intraday bars.'));
  if (v.since && v.until && v.since > v.until) {
    problems.push(t('"Since" must be on or before "until".'));
  }
  // The server allows one day of slack for time zones ahead of UTC.
  const latest = new Date(Date.now() + 86_400_000).toISOString().slice(0, 10);
  if ((v.since && v.since > latest) || (v.until && v.until > latest)) {
    problems.push(t('Dates cannot be in the future.'));
  }
  return problems;
}

/** The id of the control the first of `ingestProblems` is about. */
export function failingField(v: IngestFormValue): string {
  const request = buildIngestRequest(v);
  if (request.tickers?.length === 0 && !request.exchange) return 'ingest-tickers-input';
  if (v.kind === 'intraday' && !v.interval) return 'ingest-interval';
  const latest = new Date(Date.now() + 86_400_000).toISOString().slice(0, 10);
  const untilOnly = !!v.until && v.until > latest && !(v.since && v.since > latest);
  return untilOnly ? 'ingest-until' : 'ingest-since';
}

const MAX_LISTED = 5;

/** One sentence for the confirm dialog: what, for which tickers, from where and when. */
export function describeIngest(r: IngestRequest): string {
  const what =
    r.kind === 'intraday'
      ? t('{interval} intraday bars', { interval: r.interval ?? '' }).trim()
      : kindLabel(r.kind).toLowerCase();
  const tickers = r.tickers ?? [];
  let scope: string;
  if (tickers.length) {
    const listed = tickers.slice(0, MAX_LISTED).join(', ');
    const more =
      tickers.length > MAX_LISTED
        ? ` ${t('and {n} more', { n: tickers.length - MAX_LISTED })}`
        : '';
    const count =
      tickers.length === 1
        ? t('{n} ticker', { n: tickers.length })
        : t('{n} tickers', { n: tickers.length });
    scope = `${count} (${listed}${more})`;
  } else {
    scope = t('every ticker on {exchange}', { exchange: r.exchange ?? '' });
  }
  const range =
    (r.since ? ` ${t('since {date}', { date: r.since })}` : '') +
    (r.until ? ` ${t('until {date}', { date: r.until })}` : '');
  return t('Fetches {what} for {scope} from {source}{range} and saves them.', {
    what,
    scope,
    source: sourceLabel(r.source ?? 'eodhd'),
    range,
  });
}
