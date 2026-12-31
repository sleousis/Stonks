import { strategyDisplayName } from '../../shared/strategy-names';
import { MISSING, formatNumber, formatPercent, wordsLocale } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';

/** An R multiple ("+2.0R"), or the empty mark when no stop is known. */
export function formatR(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return MISSING;
  // Round first, so a tiny loss reads 0.0R, never -0.0R.
  const r = Math.round(value * 10) / 10 || 0;
  return `${r > 0 ? '+' : ''}${r.toFixed(1)}R`;
}

/** Closed trades a journal figure leaves out for want of a rate: how many, and why. */
export function unconvertedText(v: {
  unconverted: number;
  fx_missing: readonly string[];
  base_currency: string;
}): string {
  const values = { n: v.unconverted, from: v.fx_missing.join(', '), to: v.base_currency };
  return v.unconverted === 1
    ? t('1 trade is left out: no exchange rate from {from} to {to}.', values)
    : t('{n} trades are left out: no exchange rate from {from} to {to}.', values);
}

/** An excursion or efficiency as a percent, or the empty mark. */
export function formatShare(value: number | null | undefined, signed = false): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return MISSING;
  return formatPercent(value, { digits: 1, signed });
}

/** A rate such as the win rate, with one decimal: "27.3%". */
export function formatRate(value: number | null | undefined): string {
  return formatShare(value);
}

/** A profit factor with two decimals: "2.85". */
export function formatProfitFactor(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return MISSING;
  return formatNumber(value, { digits: 2 });
}

/** "1 trade", "3 trades". */
export function plural(n: number, word: string): string {
  return `${n} ${n === 1 ? word : word + 's'}`;
}

/** Holding time in plain words. */
export function formatHolding(days: number): string {
  if (!Number.isFinite(days) || days < 0) return MISSING;
  if (days < 1) {
    const hours = Math.round(days * 24);
    return hours <= 1 ? t('Under an hour') : t('{n} hours', { n: hours });
  }
  const rounded = Math.round(days * 10) / 10;
  return rounded === 1 ? t('1 day') : t('{n} days', { n: formatNumber(rounded, { digits: 1 }) });
}

const EXITS: Record<string, string> = {
  stop: msg('Stop'),
  signal: msg('Strategy signal'),
  exit_no_pick: msg('No new pick'),
  risk_rule: msg('Risk rule'),
  // A halt's flatten order, never "By hand" (REQ-BOOKS-INT-3).
  halt: msg('Halt'),
  manual: msg('By hand'),
  // How an option left the book (REQ-ADV-OPTLIVE-19).
  assignment: msg('Assigned'),
  exercise: msg('Exercised'),
  expiry: msg('Expired'),
};

/** Why a trade closed, in plain words. */
export function exitLabel(trigger: string | null | undefined, open: boolean): string {
  if (open) return t('Still open');
  if (!trigger) return t('Not recorded');
  const label = EXITS[trigger];
  return label ? t(label) : trigger.replace(/_/g, ' ');
}

/**
 * The sleeve's name: the strategy's display name (its title when the API
 * sends one as `sleeve_name`), or "By hand" for manual trades.
 */
export function sleeveLabel(sleeve: string, name?: string | null): string {
  if (sleeve === 'manual') return t('By hand');
  if (sleeve === 'unattributed') return t('No strategy');
  return strategyDisplayName(sleeve, { name });
}

const SOURCES: Record<string, string> = {
  broker: msg('Synced from your broker'),
  import: msg('Imported from a statement'),
};

/** Where an outside trade came from, or null for an order placed in Stonks. */
export function sourceLabel(source: string | null | undefined): string | null {
  const label = source ? SOURCES[source] : undefined;
  return label ? t(label) : null;
}

const NO_EXCURSIONS: Record<string, string> = {
  no_bars: msg('No closing price fell inside this trade, so the moves are not shown.'),
  partial_bars: msg(
    'Daily prices are missing for part of this trade, so the moves are not shown rather than guessed.',
  ),
  other_currency: msg(
    'The trade is priced in another currency than the stored prices, so the moves are not shown.',
  ),
};

/** Why worst move, best move and exit efficiency are empty, or null when they are known. */
export function excursionsNote(
  reason: string | null | undefined,
  isOpen: boolean | null | undefined = false,
): string | null {
  if (reason === 'no_bars' && isOpen)
    return t(
      'No closing price has come in since this trade opened, so the moves are not shown yet.',
    );
  const label = reason ? NO_EXCURSIONS[reason] : undefined;
  return label ? t(label) : null;
}

export function planLabel(followed: boolean | null | undefined): string {
  if (followed === true) return t('Followed the plan');
  if (followed === false) return t('Broke the plan');
  return t('Not said');
}

const GROUP_KEYS: Record<string, string> = {
  followed: msg('Followed the plan'),
  broke: msg('Broke the plan'),
  not_said: msg('Not said'),
  untagged: msg('No tag'),
  none: msg('None'),
  manual: msg('By hand'),
  strategy: msg('Strategy'),
  long: msg('Long'),
  short: msg('Short'),
  open: msg('Still open'),
  all: msg('All trades'),
};

/** A breakdown group's key in plain words. */
export function groupLabel(key: string, by: string): string {
  if (by === 'exit_trigger') return exitLabel(key === 'open' ? null : key, key === 'open');
  if (by === 'sleeve') return sleeveLabel(key);
  const label = GROUP_KEYS[key];
  return label ? t(label) : key;
}

/** "gap up, earnings" as ["gap up", "earnings"]: trimmed, lower case, no repeats. */
export function parseLabels(text: string): string[] {
  const out: string[] = [];
  for (const raw of text.split(',')) {
    const label = raw.replace(/\s+/g, ' ').trim().toLowerCase();
    if (label && !out.includes(label)) out.push(label);
  }
  return out;
}

export interface DayCell {
  /** ISO day, or null for a pad cell outside the month. */
  iso: string | null;
  day: number | null;
  pnl: number | null;
  trades: number;
}

export interface WeekRow {
  cells: DayCell[];
  /** The ISO week's total over the days shown. */
  total: number | null;
  trades: number;
}

interface DayBucket {
  key: string;
  pnl: number;
  trades: number;
}

/** One month ("2026-03") as weeks of seven cells, Monday first. */
export function monthGrid(month: string, days: readonly DayBucket[]): WeekRow[] {
  const [y, m] = month.split('-').map(Number);
  const first = new Date(Date.UTC(y, m - 1, 1));
  const count = new Date(Date.UTC(y, m, 0)).getUTCDate();
  const lead = (first.getUTCDay() + 6) % 7;
  const byDay = new Map(days.map((d) => [d.key, d]));
  const cells: DayCell[] = Array.from({ length: lead }, () => ({
    iso: null,
    day: null,
    pnl: null,
    trades: 0,
  }));
  for (let d = 1; d <= count; d++) {
    const iso = `${month}-${String(d).padStart(2, '0')}`;
    const bucket = byDay.get(iso);
    cells.push({ iso, day: d, pnl: bucket?.pnl ?? null, trades: bucket?.trades ?? 0 });
  }
  while (cells.length % 7) cells.push({ iso: null, day: null, pnl: null, trades: 0 });
  const weeks: WeekRow[] = [];
  for (let i = 0; i < cells.length; i += 7) {
    const row = cells.slice(i, i + 7);
    const traded = row.filter((c) => c.pnl !== null);
    weeks.push({
      cells: row,
      total: traded.length ? traded.reduce((s, c) => s + (c.pnl ?? 0), 0) : null,
      trades: row.reduce((s, c) => s + c.trades, 0),
    });
  }
  return weeks;
}

/** The month before or after "YYYY-MM". */
export function shiftMonth(month: string, by: number): string {
  const [y, m] = month.split('-').map(Number);
  const d = new Date(Date.UTC(y, m - 1 + by, 1));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}`;
}

/** "March 2026". */
export function monthName(month: string): string {
  const [y, m] = month.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(wordsLocale(), {
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  });
}
