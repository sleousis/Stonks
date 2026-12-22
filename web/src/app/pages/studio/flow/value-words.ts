import type { BlockValue, LimitRow } from '../../../api/models';
import { formatNumber } from '../../../core/format/format';
import { t } from '../../../core/i18n/translate';
import { isRow, say } from './flow-model';

/** Trading days in a year: how a daily chart turns into "times a year". */
export const BARS_PER_YEAR = 252;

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
      return n === 1 ? t('1 name') : t('{n} names', { n });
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
  if (!c || v?.kind !== 'yes_no') return '';
  return c.unknown
    ? t('Yes for {yes} of {of} stocks, {unknown} not known', {
        yes: c.yes,
        of: c.of,
        unknown: c.unknown,
      })
    : t('Yes for {yes} of {of} stocks', { yes: c.yes, of: c.of });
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
  barsPerYear = BARS_PER_YEAR,
): Passing {
  const days = chart.map((v) => typeof v === 'number' && passes(v, op, limit));
  const known = chart.filter((v) => typeof v === 'number').length;
  let starts = 0;
  for (let i = 1; i < days.length; i++) if (days[i] && !days[i - 1]) starts++;
  return {
    days,
    share: known ? days.filter(Boolean).length / known : 0,
    perYear: chart.length ? Math.round((starts * barsPerYear) / chart.length) : 0,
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
  const at = [...path.matchAll(/\[(\d+)\]/g)].map((m) => Number(m[1]));
  return { ...set, [top]: replaced(set[top], at, limit, flipped) };
}

function rowAt(node: unknown, at: number[]): unknown {
  if (!at.length && isRow(node)) return node;
  if (Array.isArray(node)) return rowAt(node[at[0]], at.slice(1));
  if (node && typeof node === 'object') return rowAt(Object.values(node)[0], at);
  return null;
}

/** The limit of the row at `path` as the settings hold it now, or null. */
export function limitAt(
  set: Record<string, unknown> | undefined,
  path: string,
  flipped: boolean,
): number | null {
  const top = /^\w+/.exec(path)?.[0];
  if (!set || !top) return null;
  const row = rowAt(
    set[top],
    [...path.matchAll(/\[(\d+)\]/g)].map((m) => Number(m[1])),
  );
  if (!isRow(row)) return null;
  const n = flipped ? row[0] : row[2];
  return typeof n === 'number' ? n : null;
}
