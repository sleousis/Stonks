import type { BlockValue, LimitRow } from '../../../api/models';
import { formatNumber } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { isRow, say } from './flow-model';

/** Trading days in a year: how a daily chart turns into "times a year". */
const BARS_PER_YEAR = 252;
const YEAR_MS = 365.25 * 24 * 3600 * 1000;

/**
 * Candles in a year, for "times a year": trading days on a daily strategy,
 * else counted from the days the chart covers. Null when they cover under a
 * month, which says nothing about a year.
 */
export function barsPerYear(days: readonly string[], daily: boolean): number | null {
  if (daily) return BARS_PER_YEAR;
  const span = Date.parse(days.at(-1) ?? '') - Date.parse(days[0] ?? '');
  return span >= YEAR_MS / 12 ? (days.length - 1) / (span / YEAR_MS) : null;
}

/**
 * A block's number the way a trader reads it: two decimals, none past
 * 1,000, and four significant digits under 1 so a small ratio still shows.
 */
export function figure(n: number): string {
  const size = Math.abs(n);
  if (size >= 1000) return formatNumber(n, { digits: 0 });
  if (size >= 1 || n === 0) return formatNumber(n, { digits: 2, fixed: true });
  return formatNumber(n, { digits: Math.min(8, 3 - Math.floor(Math.log10(size))) });
}

/** What a block says on the day shown, in a few words, or why it says nothing. */
export function valueText(v: BlockValue | undefined): string {
  if (!v) return '';
  if (v.not_used) return t('Not used');
  if (v.reason) return say(v.reason_text) || t('No value');
  const value = v.current;
  switch (v.kind) {
    case 'number':
      return typeof value === 'number' ? figure(value) : t('No value');
    case 'yes_no':
      return value === true ? t('Yes') : value === false ? t('No') : t('Not known');
    case 'names': {
      // The names shown: the counts of every other block cover these.
      const n = typeof value === 'number' ? value : v.count?.of;
      if (typeof n !== 'number') return '';
      return n === 1 ? t('1 stock') : t('{n} stocks', { n });
    }
    case 'picks':
    case 'holdings': {
      const h = v.holdings;
      return h ? t('Holds {held} of {places}', { held: h.held.length, places: h.places }) : '';
    }
    default:
      return '';
  }
}

/** "Yes for 7 of 20 stocks": how many of the names shown say yes. */
export function countText(v: BlockValue | undefined): string {
  const c = v?.count;
  if (c && v?.kind === 'number') {
    // A score compares: how many names, and how many had no value (REQ-FLOW-BLOCK-3).
    return c.unknown
      ? t('Stocks compared: {n}. Skipped: {unknown}.', { n: c.of - c.unknown, unknown: c.unknown })
      : t('Stocks compared: {n}.', { n: c.of });
  }
  if (!c || v?.kind !== 'yes_no') return '';
  return c.unknown
    ? t('Yes for {yes} of {of} stocks, {unknown} not known', {
        yes: c.yes,
        of: c.of,
        unknown: c.unknown,
      })
    : t('Yes for {yes} of {of} stocks', { yes: c.yes, of: c.of });
}

/**
 * A small chart in one sentence, for a screen reader (REQ-FLOW-A11Y-3):
 * "On its chart: between 24.10 and 78.20, now 41.00." or "On its chart: yes
 * 12 of the last 64 times." Empty when nothing is drawn.
 */
export function chartWords(
  chart: readonly (number | boolean | null)[],
  kind: BlockValue['kind'],
): string {
  if (kind === 'yes_no') {
    const known = chart.filter((v) => typeof v === 'boolean');
    if (!known.length) return '';
    const yes = known.filter(Boolean).length;
    return t('On its chart: yes {n} of the last {of} times.', { n: yes, of: known.length });
  }
  const spread = spreadOf(chart);
  return spread ? t('On its chart: between {low} and {high}, now {now}.', spread) : '';
}

/** The lowest, the highest and the last value of a chart, or null with under two. */
function spreadOf(
  chart: readonly (number | boolean | null)[],
): { low: string; high: string; now: string } | null {
  const nums = chart.filter((v): v is number => typeof v === 'number');
  if (nums.length < 2) return null;
  return {
    low: figure(Math.min(...nums)),
    high: figure(Math.max(...nums)),
    now: figure(nums.at(-1)!),
  };
}

/** How a limit reads after a comma: "under 30 on 12 days". */
const PASSED_ON: Readonly<Record<string, string>> = {
  '<': msg('{spread}, under {limit} on {days}.'),
  '<=': msg('{spread}, at most {limit} on {days}.'),
  '>': msg('{spread}, over {limit} on {days}.'),
  '>=': msg('{spread}, at least {limit} on {days}.'),
};

/** "RSI was between 24 and 78, now 41, under 30 on 12 days." (REQ-FLOW-A11Y-3) */
export function limitChartWords(
  row: LimitRow,
  reads: string,
  chart: readonly (number | boolean | null)[],
  limit: { value: number; words: string },
  daily: boolean,
): string {
  const spread = spreadOf(chart);
  const passed = PASSED_ON[row.op];
  if (!spread || !passed) return '';
  const n = passing(chart, row.op, limit.value).days.filter(Boolean).length;
  const one = daily ? t('1 day') : t('1 candle');
  const many = daily ? t('{n} days', { n }) : t('{n} candles', { n });
  return t(passed, {
    spread: t('{what} was between {low} and {high}, now {now}', { what: reads, ...spread }),
    limit: limit.words,
    days: n === 1 ? one : many,
  });
}

export interface Passing {
  /** For each day of the chart: does the condition pass? */
  days: boolean[];
  /** The share of days with a value on which it passes. */
  share: number;
  /** How often it starts to pass in a year, rounded. */
  perYear: number;
}

function passes(value: number, op: string, limit: number): boolean {
  switch (op) {
    case '<':
      return value < limit;
    case '<=':
      return value <= limit;
    case '>':
      return value > limit;
    case '>=':
      return value >= limit;
    default:
      return false;
  }
}

/** The days a "measure op limit" row passes on a chart (REQ-FLOW-LIVE-12). */
export function passing(
  chart: readonly (number | boolean | null)[],
  op: string,
  limit: number,
  perYear = BARS_PER_YEAR,
): Passing {
  const days = chart.map((v) => typeof v === 'number' && passes(v, op, limit));
  const known = chart.filter((v) => typeof v === 'number').length;
  let starts = 0;
  for (let i = 1; i < days.length; i++) if (days[i] && !days[i - 1]) starts++;
  return {
    days,
    share: known ? days.filter(Boolean).length / known : 0,
    perYear: chart.length ? Math.round((starts * perYear) / chart.length) : 0,
  };
}

/** The row's words, "RSI is under 30", for a screen reader and the chart's label. */
export function limitWords(
  row: LimitRow,
  reads: string,
  limit: number,
  write: (n: number) => string = figure,
): string {
  const op = { '<': 'is under', '<=': 'is at most', '>': 'is over', '>=': 'is at least' }[row.op];
  return t('{what} {op} {limit}', { what: reads, op: t(op ?? row.op), limit: write(limit) });
}

function replaced(node: unknown, at: number[], limit: number, flipped: boolean): unknown {
  if (!at.length && isRow(node)) {
    const [left, op, right] = node as [unknown, string, unknown];
    return flipped ? [limit, op, right] : [left, op, limit];
  }
  if (Array.isArray(node)) {
    const [i, ...rest] = at;
    return node.map((part, n) => (n === i ? replaced(part, rest, limit, flipped) : part));
  }
  if (node && typeof node === 'object') {
    const [[form, inner]] = Object.entries(node as Record<string, unknown>);
    return { [form]: replaced(inner, at, limit, flipped) };
  }
  return node;
}

/**
 * The settings of a rule with the limit of one row moved. `path` is the
 * server's way to a row: `all[1][0]` is row 0 of the group at row 1 of
 * `all`. Every other row stays as it was, and nothing is changed in place.
 */
export function setLimitAt(
  set: Record<string, unknown>,
  path: string,
  limit: number,
  flipped: boolean,
): Record<string, unknown> {
  const top = /^\w+/.exec(path)?.[0];
  if (!top || !(top in set)) return set;
  return { ...set, [top]: replaced(set[top], placesOf(path), limit, flipped) };
}

/** `all[1][0]` as the places in it: 1, then 0. */
function placesOf(path: string): number[] {
  return [...path.matchAll(/\[(\d+)\]/g)].map((m) => Number(m[1]));
}

/**
 * Where the editor shows the row at the server's `path`: `all[1][0]` is
 * `rows.1.0`. A "not" and a rule of one condition hold it one place deeper.
 */
export function rowOfLimit(set: Record<string, unknown> | undefined, path: string): string {
  const top = /^\w+/.exec(path)?.[0] ?? '';
  const walk = (node: unknown, at: number[], out: number[]): number[] => {
    if (Array.isArray(node) && at.length) return walk(node[at[0]], at.slice(1), [...out, at[0]]);
    if (!node || typeof node !== 'object' || Array.isArray(node)) return out;
    const [[form, inner]] = Object.entries(node);
    return walk(inner, at, form === 'not' ? [...out, 0] : out);
  };
  const start = top === 'is' || top === 'not' ? [0] : [];
  return ['rows', ...walk(set?.[top], placesOf(path), start)].join('.');
}

function rowAt(node: unknown, at: number[]): unknown {
  if (!at.length && isRow(node)) return node;
  if (Array.isArray(node)) return rowAt(node[at[0]], at.slice(1));
  if (node && typeof node === 'object') return rowAt(Object.values(node)[0], at);
  return null;
}

/** A comparison read from its other side: 30 over RSI is RSI under 30. */
const MIRRORED: Record<string, string> = { '<': '>', '<=': '>=', '>': '<', '>=': '<=' };

/**
 * Is the condition at the row's path still the one the values were worked
 * out for? The same measure, compared the same way with a fixed number. Only
 * its limit may differ, so the line can go on moving while the values follow.
 */
export function sameRow(
  block: { set?: Record<string, unknown>; in?: Record<string, unknown> | null },
  row: LimitRow,
): boolean {
  if (limitAt(block.set, row.path, !!row.flipped) === null) return false;
  const top = /^\w+/.exec(row.path)![0];
  const [left, op, right] = rowAt(block.set![top], placesOf(row.path)) as [
    unknown,
    string,
    unknown,
  ];
  const side = String(row.flipped ? right : left);
  return (block.in?.[side] ?? side) === row.reads && (row.flipped ? MIRRORED[op] : op) === row.op;
}

/** The limit of the row at `path` as the settings hold it now, or null. */
export function limitAt(
  set: Record<string, unknown> | undefined,
  path: string,
  flipped: boolean,
): number | null {
  const top = /^\w+/.exec(path)?.[0];
  if (!set || !top) return null;
  const row = rowAt(set[top], placesOf(path));
  if (!isRow(row)) return null;
  const n = flipped ? row[0] : row[2];
  return typeof n === 'number' ? n : null;
}
