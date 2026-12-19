import {
  MONEY_MASK,
  activeFormat,
  formatMoney,
  formatNumber,
  formatPercent,
  formatTime,
  wordsLocale,
} from '../../core/format/format';
import type { ChartValueFormat } from './chart-engine';

/** What a tick on the time axis marks, coarse to fine (the library's TickMarkType). */
const TICK_WORDS: readonly Intl.DateTimeFormatOptions[] = [
  { year: 'numeric' },
  { month: 'short' },
  { day: 'numeric' },
];

/**
 * The label of an intraday tick in the person's zone (REQ-ADV-XC-10). Null
 * for a daily point, which is a date and keeps the library's own label.
 */
export function axisTick(time: string | null, mark: number): string | null {
  if (!time || isDay(time)) return null;
  const words = TICK_WORDS[mark];
  if (!words) return formatTime(time);
  return new Intl.DateTimeFormat(wordsLocale(), {
    ...words,
    timeZone: activeFormat().timeZone,
  }).format(new Date(time));
}

/** Whether a point's time is a calendar date, not a moment. */
export function isDay(time: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(time);
}

const COMPACT_FROM = 100_000;
const NO_CENTS_FROM = 1_000;

/**
 * One label style for a whole price axis, picked once from the values it
 * shows, so an axis never mixes "$100K" with "$99,000.00".
 */
export function axisFormatter(
  format: ChartValueFormat | undefined,
  values: readonly number[],
  currency?: string | null,
): (v: number) => string {
  let top = 0;
  let lo = Infinity;
  let hi = -Infinity;
  for (const v of values) {
    if (!Number.isFinite(v)) continue;
    top = Math.max(top, Math.abs(v));
    lo = Math.min(lo, v);
    hi = Math.max(hi, v);
  }
  const compact = top >= COMPACT_FROM;
  switch (format) {
    case 'money':
      if (compact) return (v) => formatMoney(v, { currency, compact: true });
      if (top >= NO_CENTS_FROM) return (v) => formatMoney(v, { currency, digits: 0 });
      return (v) => formatMoney(v, { currency, price: top < 1 });
    case 'percent': {
      const digits = percentDigits(hi - lo);
      return (v) => formatPercent(v, { digits });
    }
    default:
      return (v) => formatNumber(v, { compact, digits: compact || top >= NO_CENTS_FROM ? 1 : 2 });
  }
}

/**
 * Decimals for a percent axis, from the range it spans, so the five or so
 * ticks differ ("-0.02%", "-0.04%", never "0.0%" three times). One decimal
 * from a 5-point range up, at most three.
 */
export function percentDigits(span: number): number {
  if (!Number.isFinite(span) || span <= 0) return 1;
  const step = (span * 100) / 5;
  return Math.min(3, Math.max(1, Math.ceil(-Math.log10(step))));
}

/**
 * The price band for a pane whose values barely move (one day of history, a
 * value that has not changed), or null when they span a real range. The
 * library would otherwise autoscale to a hair-thin range whose rounded ticks
 * all read the same. The band is 1% of the value each side, or 0.01 around
 * zero, wide enough for distinct rounded ticks.
 */
export function flatRange(
  values: readonly number[],
): { minValue: number; maxValue: number } | null {
  let lo = Infinity;
  let hi = -Infinity;
  for (const v of values) {
    if (!Number.isFinite(v)) continue;
    lo = Math.min(lo, v);
    hi = Math.max(hi, v);
  }
  if (lo === Infinity) return null;
  const mid = (lo + hi) / 2;
  const scale = Math.abs(mid);
  if (hi - lo > Math.max(scale * 1e-3, 1e-9)) return null;
  const pad = scale === 0 ? 0.01 : scale * 0.01;
  return { minValue: mid - pad, maxValue: mid + pad };
}

/** The price axis of a candle chart: two decimals, or the mask while money is hidden. */
export function priceAxisFormat(hidden: boolean) {
  return hidden
    ? { type: 'custom' as const, formatter: () => MONEY_MASK, minMove: 0.01 }
    : { type: 'price' as const, precision: 2, minMove: 0.01 };
}
