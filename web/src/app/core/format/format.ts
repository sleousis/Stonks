// Number and date formatting for the whole console. Use these (or the pipes
// in shared/format.pipes.ts) instead of ad-hoc toFixed() calls so every page
// shows figures the same way. Missing values render as an en dash.
//
// Locale, time zone and date style come from one place: the active display
// preferences below, which FormatService (format.service.ts) sets from the
// user's choice in Settings. They are a signal, so templates and computed()
// values that format a figure re-render when the preference changes.

import { signal } from '@angular/core';

/** Used when the API sends no currency for a figure. */
export const DEFAULT_CURRENCY = 'USD';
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

/** Languages the console's own text is written in. */
export type UiLanguage = 'en' | 'el';

/**
 * The console's language. Words a formatter spells (weekdays, months) follow
 * it, not the browser: on 2026-12-06 a Chrome profile whose first language
 * was Greek showed "Δευ" for Monday in an English console. Numbers, money
 * and the time zone keep following `activeFormat`. Stays 'en' until the
 * Greek catalogue ships (REQ-QUAL-I18N-9); its service sets it then.
 */
export const uiLanguage = signal<UiLanguage>('en');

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

type Num = number | null | undefined;

export interface NumberOptions {
  /** Prefix positive values with "+" (changes, returns, P&L). */
  signed?: boolean;
  /** 1.2K / 3.4M (axes, tight tiles). */
  compact?: boolean;
  /** Decimals. formatNumber defaults to 2 (1 when compact), formatMoney to 2. */
  digits?: number;
  /** ISO 4217 code from the API (`PortfolioView.currency`); defaults to USD. */
  currency?: string | null;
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

export function formatMoney(value: Num, opts: NumberOptions = {}): string {
  if (!isNum(value)) return MISSING;
  if (moneyHidden()) return MONEY_MASK;
  const { locale } = activeFormat();
  const options: Intl.NumberFormatOptions = opts.compact
    ? {
        style: 'currency',
        currency: opts.currency || DEFAULT_CURRENCY,
        notation: 'compact',
        minimumFractionDigits: 0,
        maximumFractionDigits: 1,
      }
    : {
        style: 'currency',
        currency: opts.currency || DEFAULT_CURRENCY,
        minimumFractionDigits: opts.digits ?? 2,
        maximumFractionDigits: opts.digits ?? 2,
      };
  return capitalSuffix(signedText(numberFormat(locale, options), value, opts.signed), locale);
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
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(value);
  if (dateOnly && dateStyle === 'iso') return value;
  const d = new Date(dateOnly ? `${value}T00:00:00Z` : value);
  if (Number.isNaN(d.getTime())) return value;
  const zone = dateOnly ? 'UTC' : timeZone;
  if (dateStyle === 'iso') return isoDate(d, zone);
  return dateFormat(wordsLocale(), { dateStyle: 'medium', timeZone: zone }).format(d);
}

/** Date and time in the preferred zone: "2026-09-26 14:05" or the locale's style. */
export function formatDateTime(value: string | null | undefined): string {
  if (!value) return MISSING;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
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

/** Clock time in the preferred zone, 24-hour: "14:05". For the tape and the session strip. */
export function formatTime(value: string | null | undefined): string {
  if (!value) return MISSING;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return dateFormat('en-GB', {
    hour: '2-digit',
    minute: '2-digit',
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
    const city = (zone.split('/').pop() ?? zone).replace(/_/g, ' ');
    return `Exchange time: ${day}${time} ${city}`;
  } catch {
    return null; // a zone this browser does not know
  }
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
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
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
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  const s = Math.max(0, Math.round((now.getTime() - d.getTime()) / 1000));
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

/** Duration between two timestamps: "850 ms", "12 s", "3 min". */
export function formatDuration(
  start: string | null | undefined,
  end: string | null | undefined,
): string {
  if (!start || !end) return MISSING;
  const ms = new Date(end).getTime() - new Date(start).getTime();
  if (!Number.isFinite(ms) || ms < 0) return MISSING;
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${Math.round(ms / 1000)} s`;
  return `${Math.round(ms / 60_000)} min`;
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
