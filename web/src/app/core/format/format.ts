// Number and date formatting for the whole console. Use these (or the pipes
// in shared/format.pipes.ts) instead of ad-hoc toFixed() calls so every page
// shows figures the same way. Missing values render as an en dash.
//
// Locale, time zone and date style come from one place: the active display
// preferences below, which FormatService (format.service.ts) sets from the
// user's choice in Settings. They are a signal, so templates and computed()
// values that format a figure re-render when the preference changes.

import { signal } from '@angular/core';

import { type Language, activeLanguage } from '../i18n/language';
import { msg, t } from '../i18n/translate';

export const MISSING = '–';

/** `iso` shows 2026-09-26 (unambiguous everywhere); `locale` follows the locale. */
export type DateStyle = 'iso' | 'locale';

/** Fully resolved preferences the formatters read. */
export interface ActiveFormat {
  /** BCP 47 tag, e.g. `en-US`, `de-DE`. */
  locale: string;
  /** IANA zone, e.g. `Europe/London`. */
  timeZone: string;
  dateStyle: DateStyle;
}

/** The browser's own locale and zone, with ISO dates: what a new user sees. */
export function browserFormat(): ActiveFormat {
  let locale = 'en-US';
  let timeZone = 'UTC';
  try {
    const resolved = new Intl.DateTimeFormat().resolvedOptions();
    locale = globalThis.navigator?.language || resolved.locale || locale;
    timeZone = resolved.timeZone || timeZone;
  } catch {
    // Keep the fallbacks.
  }
  return { locale, timeZone, dateStyle: 'iso' };
}

/** Written only by FormatService; read by every formatter below. */
export const activeFormat = signal<ActiveFormat>(browserFormat());

/** The zone times show in now, for a formatter that takes one. */
export const personZone = (): string => activeFormat().timeZone;

/** Languages the console's own text is written in. */
export type UiLanguage = Language;

/**
 * The console's language. Words a formatter spells (weekdays, months) follow
 * it, not the browser: on 2026-12-06 a Chrome profile whose first language
 * was Greek showed "Δευ" for Monday in an English console. Numbers, money
 * and the time zone keep following `activeFormat`. The same signal t()
 * reads (core/i18n/language.ts); LanguageService sets it from the person's
 * choice in Profile (REQ-QUAL-I18N-9).
 */
export const uiLanguage = activeLanguage;

const wordsCache = new Map<string, string>();

/**
 * The locale for date words: the console language, with the region of the
 * format locale when the pair exists ("en-GB" keeps "6 Dec"), else the
 * language alone ("el" gives "en").
 */
export function wordsLocale(): string {
  const language = uiLanguage();
  const locale = activeFormat().locale;
  const key = `${language}|${locale}`;
  let out = wordsCache.get(key);
  if (out === undefined) {
    out = language;
    try {
      const region = new Intl.Locale(locale).region;
      const tag = region ? `${language}-${region}` : '';
      if (tag && Intl.DateTimeFormat.supportedLocalesOf([tag]).length) {
        const resolved = new Intl.DateTimeFormat(tag).resolvedOptions().locale;
        if (resolved.toLowerCase().startsWith(language)) out = tag;
      }
    } catch {
      // A malformed tag: the language alone.
    }
    wordsCache.set(key, out);
  }
  return out;
}

/**
 * Privacy mode (roadmap 23.17): money amounts render as a mask so a screen
 * can be shared or seen over a shoulder. Percentages, counts and dates stay.
 * Written only by PrivacyService (core/privacy).
 */
export const moneyHidden = signal(false);
/** What a hidden money amount shows. Screen readers hear "hidden". */
export const MONEY_MASK = '•••••';

/** A calendar date with no time: it is never shifted by a zone. */
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

type Num = number | null | undefined;

export interface NumberOptions {
  /** Prefix positive values with "+" (changes, returns, P&L). */
  signed?: boolean;
  /** 1.2K / 3.4M (axes, tight tiles). */
  compact?: boolean;
  /**
   * Decimals. formatNumber defaults to 2 (1 when compact), formatMoney to the
   * currency's minor unit (2 for EUR, 0 for JPY).
   */
  digits?: number;
  /** formatNumber: always show `digits` decimals (one precision for a column). */
  fixed?: boolean;
}

/**
 * Money always says which currency it is in, so `currency` is not optional
 * (REQ-UX-MONEY-10): the instrument's for a quote, the portfolio's for a
 * book. Pass null only when nobody knows it. The figure then has no symbol,
 * never a guessed dollar sign.
 */
export interface MoneyOptions extends NumberOptions {
  /** ISO 4217 code from the API. */
  currency: string | null | undefined;
  /**
   * A price per share or coin, not an amount: below 1 it keeps four figures
   * after the zeros, so a coin at 0.00001234 never reads as zero.
   */
  price?: boolean;
  /** No symbol, the same rounding: only under a header that names the currency. */
  bare?: boolean;
}

// Intl formatters are costly to build; keep one per locale and option set.
const numberCache = new Map<string, Intl.NumberFormat>();
const dateCache = new Map<string, Intl.DateTimeFormat>();

function numberFormat(locale: string, options: Intl.NumberFormatOptions): Intl.NumberFormat {
  const key = `${locale}|${JSON.stringify(options)}`;
  let fmt = numberCache.get(key);
  if (!fmt) {
    fmt = new Intl.NumberFormat(locale, options);
    numberCache.set(key, fmt);
  }
  return fmt;
}

function dateFormat(locale: string, options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const key = `${locale}|${JSON.stringify(options)}`;
  let fmt = dateCache.get(key);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat(locale, options);
    dateCache.set(key, fmt);
  }
  return fmt;
}

/**
 * Format `value`, with a "+" on positive values when `signed`. A value that
 * rounds to zero reads as a plain zero: never "-0.00%" or "+$0.00".
 */
function signedText(fmt: Intl.NumberFormat, value: number, signed: boolean | undefined): string {
  const zero = fmt.format(0);
  if (fmt.format(Math.abs(value)) === zero) return zero;
  const text = fmt.format(value);
  return signed && value > 0 ? `+${text}` : text;
}

/** The decimals a currency is written with: 2 for EUR, 0 for JPY, 3 for KWD. */
export function currencyDigits(currency: string | null | undefined): number {
  const code = currencyCode(currency);
  if (!code) return 2;
  const { locale } = activeFormat();
  const options = { style: 'currency', currency: code } as const;
  return numberFormat(locale, options).resolvedOptions().maximumFractionDigits ?? 2;
}

/** The code in capitals, or null for a missing or malformed one (Intl would throw). */
function currencyCode(currency: string | null | undefined): string | null {
  const code = currency?.trim() ?? '';
  // Some vendors write pence as "GBp": in capitals that would read as pounds.
  if (code === 'GBp') return 'GBX';
  return /^[a-z]{3}$/i.test(code) ? code.toUpperCase() : null;
}

/**
 * Money in its currency, rounded to the currency's minor unit for display
 * only. Add amounts up before calling this, never after (docs/design/figures.md).
 */
export function formatMoney(value: Num, opts: MoneyOptions): string {
  if (!isNum(value)) return MISSING;
  if (moneyHidden()) return MONEY_MASK;
  const { locale } = activeFormat();
  const code = currencyCode(opts.currency);
  const least = opts.digits ?? currencyDigits(code);
  const most = opts.price && opts.digits === undefined ? priceDigits(value, least) : least;
  const options: Intl.NumberFormatOptions = {
    ...(code && !opts.bare ? { style: 'currency', currency: code } : {}),
    ...(opts.compact
      ? { notation: 'compact', minimumFractionDigits: 0, maximumFractionDigits: 1 }
      : { minimumFractionDigits: least, maximumFractionDigits: most }),
  };
  return capitalSuffix(signedText(numberFormat(locale, options), value, opts.signed), locale);
}

/**
 * Amounts in more than one currency, each apart: "US$120.00 + €40.00". They
 * are never added up without a conversion (REQ-UX-MONEY-10).
 */
export function formatMoneyApart(
  amounts: readonly { amount: number; currency: string | null | undefined }[],
): string {
  const sums = new Map<string | null, number>();
  for (const a of amounts) {
    const code = a.currency || null;
    sums.set(code, (sums.get(code) ?? 0) + a.amount);
  }
  if (!sums.size) return MISSING;
  return [...sums].map(([currency, sum]) => formatMoney(sum, { currency })).join(' + ');
}

/** The most decimals a price shows: the minor unit, or four figures below 1. */
function priceDigits(value: number, minor: number): number {
  const size = Math.abs(value);
  if (size === 0 || size >= 1) return minor;
  return Math.max(minor, Math.min(12, Math.floor(-Math.log10(size)) + 4));
}

/** A price per share or coin in its currency: `formatMoney` with `price`. */
export function formatPrice(value: Num, currency: string | null | undefined): string {
  return formatMoney(value, { currency, price: true });
}

/**
 * `value` in the decimals a price shows, never below it (`up`) or never above
 * it (`down`). A limit a person is told to type must meet the exact close,
 * which has more decimals than the page prints.
 */
export function roundPrice(
  value: number,
  currency: string | null | undefined,
  way: 'up' | 'down',
): number {
  const digits = priceDigits(value, currencyDigits(currency));
  const near = Number(value.toFixed(digits));
  const step = 10 ** -digits;
  if (way === 'up' && near < value) return Number((near + step).toFixed(digits));
  if (way === 'down' && near > value) return Number((near - step).toFixed(digits));
  return near;
}

/**
 * A quantity as it was sized: the server has already rounded it to the
 * instrument's lot, so whole lots show no decimals and a fraction keeps up
 * to four, or eight below one unit (a coin). Never rounded to a size nobody
 * holds.
 */
export function formatQuantity(value: Num): string {
  if (!isNum(value)) return MISSING;
  const fmt = numberFormat(activeFormat().locale, {
    maximumFractionDigits: Math.abs(value) < 1 ? 8 : 4,
  });
  return signedText(fmt, value, false);
}

/** `value` is a fraction: 0.0123 → "1.23%". */
export function formatPercent(value: Num, opts: NumberOptions = {}): string {
  if (!isNum(value)) return MISSING;
  const digits = opts.digits ?? 2;
  const fmt = numberFormat(activeFormat().locale, {
    style: 'percent',
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  return signedText(fmt, value, opts.signed);
}

/**
 * A plain figure: at most 2 decimals (1 when compact) unless `digits` says
 * otherwise. A tiny real value (a crypto quantity) keeps two significant
 * digits so it never reads as zero.
 */
export function formatNumber(value: Num, opts: NumberOptions = {}): string {
  if (!isNum(value)) return MISSING;
  const { locale } = activeFormat();
  const tiny = opts.digits === undefined && value !== 0 && Math.abs(value) < 0.01;
  const fmt = numberFormat(
    locale,
    tiny
      ? { maximumSignificantDigits: 2 }
      : {
          notation: opts.compact ? 'compact' : 'standard',
          ...(opts.fixed && opts.digits !== undefined
            ? { minimumFractionDigits: opts.digits }
            : {}),
          maximumFractionDigits: opts.digits ?? (opts.compact ? 1 : 2),
        },
  );
  return capitalSuffix(signedText(fmt, value, opts.signed), locale);
}

/**
 * English locales such as en-GB write compact figures as "61.5m" and "3bn".
 * Show K, M, B and T everywhere so volumes and axes read the same.
 */
function capitalSuffix(text: string, locale: string): string {
  if (!locale.toLowerCase().startsWith('en')) return text;
  return text.replace(/(\d)(k|m|bn|tn)$/, (_, d: string, s: string) => d + s[0].toUpperCase());
}

/**
 * A calendar date. Date-only strings ("2026-09-26") are never shifted by the
 * time zone; timestamps are shown as the date in the preferred zone.
 * ISO style: "2026-09-26"; locale style: "Sep 26, 2026" / "26 Sept 2026".
 */
export function formatDate(value: string | null | undefined): string {
  if (!value) return MISSING;
  const { timeZone, dateStyle } = activeFormat();
  const dateOnly = DATE_ONLY.test(value);
  if (dateOnly && dateStyle === 'iso') return value;
  const d = dateOnly ? new Date(`${value}T00:00:00Z`) : parseInstant(value);
  if (!d) return value;
  const zone = dateOnly ? 'UTC' : timeZone;
  if (dateStyle === 'iso') return isoDate(d, zone);
  return dateFormat(wordsLocale(), { dateStyle: 'medium', timeZone: zone }).format(d);
}

/** A calendar month in words, from `2024-03`: "March 2024". */
export function formatMonth(value: string): string {
  const d = new Date(`${value}-01T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return value;
  return dateFormat(wordsLocale(), { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(d);
}

/** Date and time in the preferred zone: "2026-09-26 14:05" or the locale's style. */
export function formatDateTime(value: string | null | undefined): string {
  if (!value) return MISSING;
  const d = parseInstant(value);
  if (!d) return value;
  const { timeZone, dateStyle } = activeFormat();
  if (dateStyle === 'locale') {
    return dateFormat(wordsLocale(), { dateStyle: 'medium', timeStyle: 'short', timeZone }).format(
      d,
    );
  }
  const time = dateFormat('en-GB', {
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
    timeZone,
  }).format(d);
  return `${isoDate(d, timeZone)} ${time}`;
}

/** An instant in UTC, whatever the preferred zone: "2026-09-26 11:05". */
export function formatInstantUtc(value: string | null | undefined): string {
  const d = value ? parseInstant(value) : null;
  return d ? d.toISOString().slice(0, 16).replace('T', ' ') : MISSING;
}

/** Clock time in the preferred zone, 24-hour: "14:05". For the tape and the session strip. */
export function formatTime(value: string | null | undefined): string {
  if (!value) return MISSING;
  const d = parseInstant(value);
  if (!d) return value;
  return dateFormat('en-GB', {
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
    timeZone: activeFormat().timeZone,
  }).format(d);
}

/** Clock time with seconds in the preferred zone, 24-hour: "14:05:30". For bars of seconds. */
export function formatClock(value: string | null | undefined): string {
  if (!value) return MISSING;
  const d = parseInstant(value);
  if (!d) return value;
  return dateFormat('en-GB', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
    timeZone: activeFormat().timeZone,
  }).format(d);
}

/**
 * The same moment in an exchange's own zone, for a tooltip beside a time
 * shown in the person's zone (REQ-UX-DS-7): "Exchange time: 09:30 New
 * York", with the weekday when the exchange is on another day. Null without
 * a time or a zone the browser knows.
 */
export function exchangeTime(
  value: string | null | undefined,
  zone: string | null | undefined,
): string | null {
  if (!value || !zone) return null;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return null;
  try {
    const time = dateFormat('en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
      timeZone: zone,
    }).format(d);
    const { locale, timeZone } = activeFormat();
    const otherDay = isoDate(d, zone) !== isoDate(d, timeZone);
    const day = otherDay
      ? `${dateFormat(locale, { weekday: 'short', timeZone: zone }).format(d)} `
      : '';
    return t('Exchange time: {time}', { time: `${day}${time} ${zoneCity(zone)}` });
  } catch {
    return null; // a zone this browser does not know
  }
}

/**
 * A submit window, deadline or session time in the viewer's zone, with the
 * exchange's own time written next to it (REQ-EXEC-ORD-12), not only in a
 * tooltip that a phone cannot show.
 */
export function marketDateTime(
  value: string | null | undefined,
  zone: string | null | undefined,
): string {
  const own = formatDateTime(value);
  const there = exchangeTime(value, zone);
  return there ? `${own} (${there})` : own;
}

/** {@link marketDateTime} with clock times alone: "15:30 (Exchange time: 09:30 New York)". */
export function marketTime(
  value: string | null | undefined,
  zone: string | null | undefined,
): string {
  const own = formatTime(value);
  const there = exchangeTime(value, zone);
  return there ? `${own} (${there})` : own;
}

/**
 * A chart point's time: a daily bar is a date and never shifts, an intraday
 * bar is a moment in the person's zone, with the exchange's time when known.
 */
export function formatPoint(value: string | null | undefined, zone?: string | null): string {
  return value && DATE_ONLY.test(value) ? formatDate(value) : marketDateTime(value, zone);
}

/** The zone times show in, named: "Berlin (GMT+1)", "UTC". */
export function zoneName(now: Date = new Date()): string {
  const { timeZone } = activeFormat();
  const city = zoneCity(timeZone);
  if (!timeZone.includes('/')) return city;
  const offset = dateFormat('en-GB', { timeZone, timeZoneName: 'shortOffset' })
    .formatToParts(now)
    .find((p) => p.type === 'timeZoneName')?.value;
  return offset ? `${city} (${offset})` : city;
}

function zoneCity(zone: string): string {
  return (zone.split('/').pop() ?? zone).replace(/_/g, ' ');
}

/** A day spelled out in the preferred zone, in the console's language: "Sunday, September 27". */
export function formatLongDay(value: Date | string): string {
  const d = typeof value === 'string' ? new Date(value) : value;
  if (Number.isNaN(d.getTime())) return MISSING;
  const { timeZone } = activeFormat();
  return dateFormat(wordsLocale(), {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    timeZone,
  }).format(d);
}

/** Short weekday in the preferred zone, in the console's language: "Mon". */
export function formatWeekday(value: string | null | undefined): string {
  if (!value) return MISSING;
  const d = parseInstant(value);
  if (!d) return value;
  return dateFormat(wordsLocale(), { weekday: 'short', timeZone: activeFormat().timeZone }).format(
    d,
  );
}

/** A day as YYYY-MM-DD in the preferred zone (for date inputs): today by default. */
export function isoDay(d: Date = new Date()): string {
  return isoDate(d, activeFormat().timeZone);
}

function isoDate(d: Date, timeZone: string): string {
  // en-CA formats dates as YYYY-MM-DD.
  return dateFormat('en-CA', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    timeZone,
  }).format(d);
}

/** "3m", "2h", "4d" ago; for recency columns. */
export function formatAgo(value: string | null | undefined, now: Date = new Date()): string {
  if (!value) return MISSING;
  const d = parseInstant(value);
  if (!d) return value;
  const s = Math.max(0, Math.round((now.getTime() - d.getTime()) / 1000));
  if (s < 60) return t('just now');
  if (s < 3600) return t('{n}m ago', { n: Math.floor(s / 60) });
  if (s < 86400) return t('{n}h ago', { n: Math.floor(s / 3600) });
  return t('{n}d ago', { n: Math.floor(s / 86400) });
}

export interface AgoText {
  /** "1m ago", or the date once older than 7 days. */
  text: string;
  /** The full date and time in the preferred zone. */
  full: string;
  /** ISO instant for a `<time datetime>` attribute; empty when missing. */
  datetime: string;
  /** What a screen reader hears: "1 minute ago, 2026-12-06 18:22". */
  label: string;
}

/** Spoken "time ago", one and many, for each unit. */
const AGO_UNITS: readonly [number, string, string][] = [
  [86400, msg('{n} day ago'), msg('{n} days ago')],
  [3600, msg('{n} hour ago'), msg('{n} hours ago')],
  [60, msg('{n} minute ago'), msg('{n} minutes ago')],
];

/** Time ago for a table cell, with the full time beside it for `<time>` and readers. */
export function formatAgoFull(value: string | null | undefined, now: Date = new Date()): AgoText {
  const d = value ? parseInstant(value) : null;
  if (!value || !d) {
    const text = value || MISSING;
    return { text, full: text, datetime: '', label: value || t('Not available') };
  }
  const full = formatDateTime(value);
  const s = Math.max(0, Math.round((now.getTime() - d.getTime()) / 1000));
  if (s >= 7 * 86400) {
    return { text: formatDate(d.toISOString()), full, datetime: d.toISOString(), label: full };
  }
  let spoken = t('Just now');
  for (const [size, one, many] of AGO_UNITS) {
    if (s >= size) {
      const n = Math.floor(s / size);
      spoken = t(n === 1 ? one : many, { n });
      break;
    }
  }
  return {
    text: formatAgo(value, now),
    full,
    datetime: d.toISOString(),
    label: `${spoken}, ${full}`,
  };
}

/** Duration between two timestamps: "Under 1 s", "12 s", "3 min". */
export function formatDuration(
  start: string | null | undefined,
  end: string | null | undefined,
): string {
  const a = parseInstant(start);
  const b = parseInstant(end);
  if (!a || !b) return MISSING;
  return formatMs(b.getTime() - a.getTime());
}

/**
 * A length of time in milliseconds: "Under 1 s", "12 s", "3 min",
 * "1 h 5 min", "1 d 2 h". Never "0 ms": a job that took no time took
 * under a second.
 */
export function formatMs(ms: Num): string {
  if (!isNum(ms) || ms < 0) return MISSING;
  if (ms < 1000) return t('Under 1 s');
  if (ms < 60_000) return t('{n} s', { n: Math.round(ms / 1000) });
  const min = Math.round(ms / 60_000);
  if (min < 60) return t('{n} min', { n: min });
  const totalMin = Math.round(ms / 60_000);
  if (totalMin < 24 * 60) {
    const h = Math.floor(totalMin / 60);
    const m = totalMin % 60;
    return m ? t('{h} h {m} min', { h, m }) : t('{h} h', { h });
  }
  const totalH = Math.round(ms / 3_600_000);
  const d = Math.floor(totalH / 24);
  const h = totalH % 24;
  return h ? t('{d} d {h} h', { d, h }) : t('{d} d', { d });
}

/**
 * A timestamp as an instant. One with no zone ("2026-12-06T18:23:00", as
 * SQLite stores it) is UTC, never the browser's local time. Null when
 * missing or unreadable.
 */
export function parseInstant(value: string | null | undefined): Date | null {
  if (!value) return null;
  let text = value.trim();
  const naive = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.exec(text);
  if (naive) {
    // Keep milliseconds only: some engines refuse microseconds.
    text = text.replace(' ', 'T').replace(/(\.\d{3})\d+$/, '$1') + 'Z';
  }
  const d = new Date(text);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** At most `sig` significant digits, trailing zeros dropped; large values as integers. */
export function formatSignificant(value: Num, sig = 3): string {
  if (!isNum(value)) return MISSING;
  const { locale } = activeFormat();
  const options: Intl.NumberFormatOptions =
    Math.abs(value) >= 10 ** (sig - 1)
      ? { maximumFractionDigits: 0 }
      : { maximumSignificantDigits: sig };
  return signedText(numberFormat(locale, options), value, false);
}

/** A multiple: 2.78049 → "2.78x". */
export function formatRatio(value: Num): string {
  if (!isNum(value)) return MISSING;
  return `${formatSignificant(value, 3)}x`;
}

/**
 * One precision for a whole column: the fewest decimals between `min` and
 * `max` that keep every distinct value distinct. With `exact` (default) it
 * also keeps up to 2 decimals a value really has, so 2.1, 2.02 and 0.8 read
 * 2.10, 2.02 and 0.80, not 2.1, 2.0 and 0.8.
 */
export function columnDigits(values: readonly Num[], min = 0, max = 4, exact = true): number {
  const nums = values.filter(isNum);
  const distinct = new Set(nums.map((v) => v.toFixed(max))).size;
  let d = max;
  for (let i = min; i < max; i++) {
    if (new Set(nums.map((v) => v.toFixed(i))).size === distinct) {
      d = i;
      break;
    }
  }
  if (!exact) return d;
  const needed = Math.max(
    0,
    ...nums.map((v) => (v.toFixed(max).split('.')[1] ?? '').replace(/0+$/, '').length),
  );
  return Math.max(d, Math.min(needed, Math.max(min, 2), max));
}

/** Words written in capitals, and the ones with their own spelling. */
const TAG_WORDS: Readonly<Record<string, string>> = {
  etf: 'ETF',
  atr: 'ATR',
  rs: 'RS',
  rr: 'R:R',
  ema: 'EMA',
  sma: 'SMA',
  vix: 'VIX',
  rsi: 'RSI',
  macd: 'MACD',
  iv: 'IV',
  ic: 'IC',
  us: 'US',
  eu: 'EU',
  uk: 'UK',
  usd: 'USD',
  eur: 'EUR',
  gbp: 'GBP',
  pnl: 'P&L',
  tca: 'TCA',
  api: 'API',
  id: 'ID',
};

/** A system word as a label: "range_breakout" → "Range breakout", "min_rr" → "Min R:R". */
export function humanizeTag(raw: string): string {
  const words = raw
    .trim()
    .split(/[\s_-]+/)
    .filter(Boolean);
  return words
    .map((w, i) => {
      const lower = w.toLowerCase();
      if (TAG_WORDS[lower]) return TAG_WORDS[lower];
      return i === 0 ? lower.charAt(0).toUpperCase() + lower.slice(1) : lower;
    })
    .join(' ');
}

/** CSS class for a signed figure: "gain" / "loss" / "". */
export function toneClass(value: Num): 'gain' | 'loss' | '' {
  if (!isNum(value) || value === 0) return '';
  return value > 0 ? 'gain' : 'loss';
}

function isNum(value: Num): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

/**
 * A money figure split for a headline: the whole part, then the cents and
 * any currency after them, which the headline sets in the muted ink.
 * "$10,412.37" gives ["$10,412", ".37"]. A masked or odd figure stays whole.
 */
export function splitMoney(text: string): [string, string] {
  const m = /^(.*\d)([.,]\d{1,2})(\D*)$/.exec(text);
  return m ? [m[1], m[2] + m[3]] : [text, ''];
}

/**
 * A country's name from its ISO 3166-1 alpha-2 code, in the console's
 * language ("GR" is Greece, or Ελλάδα in Greek). The code itself when the
 * browser cannot name it.
 */
export function formatCountry(code: string | null | undefined): string {
  if (!code) return MISSING;
  try {
    return new Intl.DisplayNames([wordsLocale()], { type: 'region' }).of(code) ?? code;
  } catch {
    return code;
  }
}
