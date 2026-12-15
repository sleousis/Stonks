import type {
  DividendEvent,
  EarningsEvent,
  EconomicEvent,
  FilingEvent,
  HeldIn,
  SentimentDay,
} from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import {
  MISSING,
  formatDate,
  formatMoney,
  formatNumber,
  formatAgo,
  formatTime,
  marketTime,
  isoDay,
  wordsLocale,
} from '../../core/format/format';

export type CalendarScope = 'holdings' | 'watchlists' | 'tickers' | 'all';

/** Whose events the page shows. */
export interface ScopeState {
  scope: CalendarScope;
  /** One of your watchlists, or null for all of them (scope `watchlists`). */
  watchlistId: string | null;
  /** Scope `tickers`. */
  tickers: readonly string[];
}

/** The longest window one calendar read may span (the API refuses more). */
export const MAX_WINDOW_DAYS = 120;

/** "aapl.us, msft.us\nnvda.us" to ["AAPL.US", "MSFT.US", "NVDA.US"], no repeats. */
export function parseTickers(text: string): string[] {
  const out: string[] = [];
  for (const raw of text.split(/[\s,;]+/)) {
    const t = raw.trim().toUpperCase();
    if (t && !out.includes(t)) out.push(t);
  }
  return out;
}

/** Country codes for the economic filter: two letters or a region such as EU. */
export function parseCountries(text: string): string[] {
  return parseTickers(text).filter((c) => /^[A-Z]{2,3}$/.test(c));
}

/**
 * The scope part of a calendar or news query, or null when it cannot be
 * asked yet (scope `tickers` with no tickers).
 */
export function scopeQuery(s: ScopeState): {
  scope: CalendarScope;
  watchlist_id?: string;
  tickers?: string;
} | null {
  switch (s.scope) {
    case 'watchlists':
      return s.watchlistId
        ? { scope: 'watchlists', watchlist_id: s.watchlistId }
        : { scope: 'watchlists' };
    case 'tickers':
      return s.tickers.length ? { scope: 'tickers', tickers: s.tickers.join(',') } : null;
    default:
      return { scope: s.scope };
  }
}

/** `YYYY-MM-DD` plus `days` (negative goes back). Date-only, no time zone shift. */
export function addDays(iso: string, days: number): string {
  const [y, m, d] = iso.split('-').map(Number);
  const t = new Date(Date.UTC(y, m - 1, d + days));
  return t.toISOString().slice(0, 10);
}

/** Whole days from `start` to `end` (both `YYYY-MM-DD`). */
export function daysBetween(start: string, end: string): number {
  const a = Date.parse(`${start}T00:00:00Z`);
  const b = Date.parse(`${end}T00:00:00Z`);
  return Math.round((b - a) / 86_400_000);
}

/** What is wrong with a window, or null. */
export function windowError(start: string, end: string): string | null {
  if (!start || !end) return t('Pick both dates.');
  const span = daysBetween(start, end);
  if (Number.isNaN(span)) return t('Pick both dates.');
  if (span < 0) return t('The end comes before the start.');
  if (span > MAX_WINDOW_DAYS) return t('Pick at most {n} days.', { n: MAX_WINDOW_DAYS });
  return null;
}

/** When in the day a company reports. */
export function timingLabel(value: EarningsEvent['before_after_market']): string {
  switch (value) {
    case 'before':
      return t('Before the open');
    case 'during':
      return t('During the day');
    case 'after':
      return t('After the close');
    default:
      return t('Time not given');
  }
}

/**
 * When a company reports, with the open or close it sits next to in the
 * person's zone and the exchange's (REQ-UNIV-CAL-19): "After the close,
 * 22:00 (Exchange time: 16:00 New York)". The report's date is a date at
 * the exchange and stays as it is.
 */
export function reportTiming(e: EarningsEvent): string {
  const label = timingLabel(e.before_after_market);
  if (!e.session_edge_at) return label;
  return t('{timing}, {time}', {
    timing: label,
    time: marketTime(e.session_edge_at, e.exchange_time_zone),
  });
}

/** What an economic release compares against. */
/** How much a release tends to move markets, in plain words. */
export function importanceLabel(value: EconomicEvent['importance']): string {
  switch (value) {
    case 'high':
      return t('High');
    case 'medium':
      return t('Medium');
    default:
      return t('Low');
  }
}

export function comparisonLabel(value: EconomicEvent['comparison']): string {
  switch (value) {
    case 'mom':
      return t('Month on month');
    case 'qoq':
      return t('Quarter on quarter');
    case 'yoy':
      return t('Year on year');
    default:
      return t('Level');
  }
}

type ReleaseKind = Pick<EconomicEvent, 'event_type' | 'comparison'>;

/** "CPI (year on year)": the release with what it compares, in one cell. */
export function economicRelease(e: ReleaseKind): string {
  if (e.comparison === 'none') return e.event_type;
  return `${e.event_type} (${comparisonLabel(e.comparison).toLowerCase()})`;
}

/**
 * The unit of a release's figures, read from what it is: changes and rates
 * are percent, payrolls are thousands of jobs, anything else (an index such
 * as a PMI) has none.
 */
function economicUnit(e: ReleaseKind): '%' | 'K jobs' | '' {
  const name = e.event_type.toLowerCase();
  if (/payroll|employment change|\bjobs\b/.test(name)) return 'K jobs';
  if (e.comparison !== 'none' || /\brate\b|inflation|\bcpi\b|\bppi\b|yield/.test(name)) return '%';
  return '';
}

/** "2.5%", "210K jobs", "52.1". */
export function economicValue(value: number | null | undefined, e: ReleaseKind): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return MISSING;
  const unit = economicUnit(e);
  const text = formatNumber(value);
  if (unit === '%') return `${text}%`;
  if (unit === 'K jobs') return t('{n}K jobs', { n: text });
  return text;
}

/** Sentiment scores run from -1 to 1. Words, so it never rests on colour alone. */
export function sentimentWord(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return msg('No score');
  if (value >= 0.15) return msg('Positive');
  if (value <= -0.15) return msg('Negative');
  return msg('Neutral');
}

export interface SentimentSummary {
  ticker: string;
  /** The newest day's score. */
  latest: number | null;
  latestDay: string | null;
  /** Mean of the scored days, weighted by articles when counts are given. */
  average: number | null;
  articles: number;
  days: number;
}

/** One row per ticker from the daily sentiment (oldest first from the API). */
export function summarizeSentiment(days: readonly SentimentDay[]): SentimentSummary[] {
  const byTicker = new Map<string, SentimentDay[]>();
  for (const d of days) {
    const list = byTicker.get(d.ticker) ?? [];
    list.push(d);
    byTicker.set(d.ticker, list);
  }
  const out: SentimentSummary[] = [];
  for (const [ticker, list] of byTicker) {
    const sorted = [...list].sort((a, b) => a.day.localeCompare(b.day));
    const scored = sorted.filter((d) => typeof d.sentiment === 'number');
    let weight = 0;
    let total = 0;
    for (const d of scored) {
      const w = d.article_count && d.article_count > 0 ? d.article_count : 1;
      weight += w;
      total += (d.sentiment as number) * w;
    }
    const last = scored.at(-1) ?? null;
    out.push({
      ticker,
      latest: last ? (last.sentiment as number) : null,
      latestDay: last?.day ?? null,
      average: weight ? total / weight : null,
      articles: sorted.reduce((n, d) => n + (d.article_count ?? 0), 0),
      days: sorted.length,
    });
  }
  return out.sort((a, b) => a.ticker.localeCompare(b.ticker));
}

/** Only http(s) links leave the console. */
export function safeUrl(url: string | null | undefined): string | null {
  return url && /^https?:\/\//i.test(url) ? url : null;
}

/** What a filing announces: each item's name, or "Item 5.02" when no name is known. */
export function filingItemsLabel(f: { items?: string[]; item_names?: string[] }): string {
  const items = f.items ?? [];
  const names = f.item_names ?? [];
  return items.map((code, i) => names[i]?.trim() || t('Item {code}', { code })).join(', ');
}

/** The kinds of event on the agenda. */
export type AgendaKind = 'earnings' | 'dividend' | 'economic' | 'filing';

/** A figure on an agenda row: "Estimate $1.60". */
export interface AgendaFigure {
  label: string;
  value: string;
}

/** One event on the agenda, ready to render. */
export interface AgendaItem {
  key: string;
  kind: AgendaKind;
  /** YYYY-MM-DD in the preferred zone. */
  day: string;
  /** Sorts within the day. */
  at: string;
  /** "After close", "14:30", "Ex-date". */
  when: string;
  /** A ticker to chart, or null for an economic release. */
  ticker: string | null;
  title: string;
  meta: string;
  figures: AgendaFigure[];
  /** Economic releases: High, Medium or Low. */
  importance?: string;
  /** Filings: the document on the SEC site (http(s) only). */
  url?: string | null;
  form?: string;
  /** Earnings: the company has not confirmed the date (REQ-UNIV-CAL-5). */
  estimated?: boolean;
  /** Your holdings: the portfolios that hold the ticker (REQ-UNIV-CAL-9). */
  holders?: HeldIn[];
}

/** A day of the agenda: its date and the events on it. */
export interface AgendaDay {
  day: string;
  items: AgendaItem[];
}

/** The chip text of each kind. */
export const KIND_LABELS: Record<AgendaKind, string> = {
  earnings: msg('Earnings'),
  dividend: msg('Ex-dividend'),
  economic: msg('Economic'),
  filing: msg('Filing'),
};

/** A short "when" for an earnings report. */
export function timingShort(value: EarningsEvent['before_after_market']): string {
  switch (value) {
    case 'before':
      return t('Before open');
    case 'during':
      return t('In session');
    case 'after':
      return t('After close');
    default:
      return t('No time');
  }
}

/** A timestamp's day in the preferred zone. */
function zoneDay(value: string): string {
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value.slice(0, 10) : isoDay(d);
}

const TIMING_ORDER: Record<string, string> = { before: '0', during: '1', after: '2' };

export function earningsItem(e: EarningsEvent): AgendaItem {
  const money = (v: number | null | undefined) =>
    formatMoney(v, { currency: e.currency ?? undefined });
  const figures: AgendaFigure[] = [{ label: msg('Estimate'), value: money(e.eps_estimate) }];
  if (e.eps_actual != null) figures.push({ label: msg('Actual'), value: money(e.eps_actual) });
  if (typeof e.surprise_percent === 'number') {
    const pct = formatNumber(e.surprise_percent, { digits: 1, signed: true });
    figures.push({ label: msg('Surprise'), value: `${pct}%` });
  }
  const quarter = e.period_end
    ? t('quarter ending {date}', { date: formatDate(e.period_end) })
    : '';
  return {
    key: `e|${e.ticker}|${e.period_end}`,
    kind: 'earnings',
    day: e.report_date,
    at: TIMING_ORDER[e.before_after_market ?? ''] ?? '3',
    when: timingShort(e.before_after_market),
    ticker: e.ticker,
    title: e.ticker,
    meta: [e.name, reportTiming(e), quarter].filter(Boolean).join(', '),
    figures,
    estimated: isEstimated(e),
  };
}

/** The company has not confirmed this report date (REQ-UNIV-CAL-5). */
export function isEstimated(e: EarningsEvent): boolean {
  return e.date_status === 'estimated';
}

/** "After the close, 22:00, estimated date" for the table view. */
export function reportWhen(e: EarningsEvent): string {
  const when = reportTiming(e);
  return isEstimated(e) ? t('{when}, estimated date', { when }) : when;
}

/**
 * The agenda items with the portfolios that hold each ticker, for the
 * holdings scope (REQ-UNIV-CAL-9). Items without a holder stay as they are.
 */
export function withHolders(
  items: AgendaItem[],
  heldIn: Record<string, HeldIn[]> | null | undefined,
): AgendaItem[] {
  if (!heldIn) return items;
  return items.map((item) => {
    const holders = item.ticker ? heldIn[item.ticker] : undefined;
    return holders?.length ? { ...item, holders } : item;
  });
}

/** How fresh the stored calendars are (REQ-UNIV-CAL-21). */
export interface Freshness {
  tone: 'ok' | 'stale' | 'never';
  text: string;
}

export function calendarFreshness(
  refreshedAt: string | null | undefined,
  stale: boolean | null | undefined,
  now: Date = new Date(),
): Freshness {
  if (!refreshedAt) {
    return { tone: 'never', text: t('The calendars have not been updated yet.') };
  }
  const when = formatAgo(refreshedAt, now);
  if (stale) {
    return {
      tone: 'stale',
      text: t(
        'The calendars were last updated {when}. The morning update has not run since, so events may be missing or out of date.',
        { when },
      ),
    };
  }
  return { tone: 'ok', text: t('Calendars updated {when}.', { when }) };
}

export function dividendItem(d: DividendEvent): AgendaItem {
  const figures: AgendaFigure[] = [
    {
      label: msg('Amount'),
      value: formatMoney(d.amount, { currency: d.currency ?? undefined }),
    },
  ];
  if (d.pay_date) figures.push({ label: msg('Paid'), value: formatDate(d.pay_date) });
  const record = d.record_date ? t('record {date}', { date: formatDate(d.record_date) }) : '';
  return {
    key: `d|${d.ticker}|${d.ex_date}`,
    kind: 'dividend',
    day: d.ex_date,
    at: '0',
    when: t('Ex-date'),
    ticker: d.ticker,
    title: d.ticker,
    meta: [d.name, record].filter(Boolean).join(', '),
    figures,
  };
}

export function economicItem(e: EconomicEvent): AgendaItem {
  return {
    key: `x|${e.country}|${e.event_time}|${e.event_type}|${e.comparison}`,
    kind: 'economic',
    day: zoneDay(e.event_time),
    at: e.event_time,
    when: formatTime(e.event_time),
    ticker: null,
    title: economicRelease(e),
    meta: [e.country, e.period].filter(Boolean).join(', '),
    importance: importanceLabel(e.importance),
    figures: [
      { label: msg('Actual'), value: economicValue(e.actual, e) },
      { label: msg('Estimate'), value: economicValue(e.estimate, e) },
      { label: msg('Previous'), value: economicValue(e.previous, e) },
    ],
  };
}

export function filingItem(f: FilingEvent): AgendaItem {
  return {
    key: `f|${f.ticker}|${f.accepted_at}|${f.form}`,
    kind: 'filing',
    day: zoneDay(f.accepted_at),
    at: f.accepted_at,
    when: formatTime(f.accepted_at),
    ticker: f.ticker,
    title: f.ticker,
    meta: [f.name, filingItemsLabel(f)].filter(Boolean).join(', '),
    figures: [],
    url: safeUrl(f.url),
    form: f.form,
  };
}

/** Events grouped by day: days in order (newest first when `newestFirst`), events by time. */
export function groupByDay(items: readonly AgendaItem[], newestFirst = false): AgendaDay[] {
  const byDay = new Map<string, AgendaItem[]>();
  for (const it of items) {
    const list = byDay.get(it.day) ?? [];
    list.push(it);
    byDay.set(it.day, list);
  }
  const dir = newestFirst ? -1 : 1;
  return [...byDay.entries()]
    .sort(([a], [b]) => dir * a.localeCompare(b))
    .map(([day, list]) => ({
      day,
      items: [...list].sort((a, b) => dir * a.at.localeCompare(b.at) || a.key.localeCompare(b.key)),
    }));
}

/** "Mon 13 Oct": the day row of the agenda, in the console's language. */
export function agendaDayLabel(day: string): string {
  const d = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return day;
  return new Intl.DateTimeFormat(wordsLocale(), {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    timeZone: 'UTC',
  }).format(d);
}

/** "Today", "Tomorrow", "Yesterday" or null, beside the day row. */
export function relativeDay(day: string, today = isoDay()): string | null {
  const span = daysBetween(today, day);
  if (span === 0) return t('Today');
  if (span === 1) return t('Tomorrow');
  if (span === -1) return t('Yesterday');
  return null;
}
