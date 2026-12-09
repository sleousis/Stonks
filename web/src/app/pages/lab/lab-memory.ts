import { t } from '../../core/i18n/translate';
import type { SuiteChoice, SuitePreset, WindowForm } from './lab-requests';
import { fallbackLockboxStart, labWindow } from './lockbox';

/**
 * What the Lab remembers in this browser (ux-ease flow 4): the person's
 * last strategy, basket, named suite and window, and whether Advanced is
 * open. Nothing leaves the browser; a blocked or broken store reads as
 * nothing kept.
 */
export const LAST_KEY = 'stonks.lab.last';
export const ADVANCED_KEY = 'stonks.lab.advanced';
/** The old Simple or Advanced switch, read once so its choice carries over. */
const OLD_VIEW_KEY = 'stonks.lab.view';

/** A window that ends today, in whole months, rolls forward; any other keeps its dates. */
export type MemoryWindow = { months: number } | { start: string; end: string };

export interface LabMemory {
  classPath?: string;
  tickers?: string;
  universeId?: string;
  suite?: SuitePreset;
  months?: number;
  start?: string;
  end?: string;
}

const SUITES = new Set<string>(['quick', 'standard', 'promotion']);
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const MAX_MONTHS = 120;

function isoDay(d: Date): string {
  return d.toISOString().slice(0, 10);
}

function utcDay(today: Date): Date {
  return new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate()));
}

function monthsBack(today: Date, months: number): string {
  const d = utcDay(today);
  d.setUTCMonth(d.getUTCMonth() - months);
  return isoDay(d);
}

/** `{ months: 12 }` when the window is the last whole N months, else its dates. */
export function memoryWindow(start: string, end: string, today = new Date()): MemoryWindow {
  if (end === isoDay(utcDay(today))) {
    for (let n = 1; n <= MAX_MONTHS; n++) {
      if (monthsBack(today, n) === start) return { months: n };
    }
  }
  return { start, end };
}

/**
 * The window to run on: the kept dates, else a kept length (or two years)
 * that ends the day before the lockbox (REQ-LAB-DATA-12), which lab runs
 * never read. With the lockbox off it ends today. `lockboxStart` is the server's (null when it is off); the
 * 12-month default stands in until it is known.
 */
export function windowFromMemory(
  m: Partial<MemoryWindow> & LabMemory,
  today = new Date(),
  lockboxStart: string | null = fallbackLockboxStart(today),
): Pick<WindowForm, 'start' | 'end'> {
  if (m.start && m.end) return { start: m.start, end: m.end };
  // With the lockbox off, the last 12 months up to today, as before it.
  return labWindow(lockboxStart, today, m.months ?? (lockboxStart ? 24 : 12));
}

/** "the last 12 months", "the last month" or "2024-01-02 to 2025-01-02". */
export function windowWords(w: MemoryWindow): string {
  if ('months' in w)
    return w.months === 1 ? t('the last month') : t('the last {n} months', { n: w.months });
  return t('{start} to {end}', { start: w.start, end: w.end });
}

function clean(raw: unknown): LabMemory {
  if (!raw || typeof raw !== 'object') return {};
  const r = raw as Record<string, unknown>;
  const out: LabMemory = {};
  const text = (k: 'classPath' | 'tickers' | 'universeId') => {
    if (typeof r[k] === 'string') out[k] = r[k] as string;
  };
  text('classPath');
  text('tickers');
  text('universeId');
  if (typeof r['suite'] === 'string' && SUITES.has(r['suite'])) {
    out.suite = r['suite'] as SuitePreset;
  }
  const months = r['months'];
  if (typeof months === 'number' && Number.isInteger(months) && months > 0) {
    out.months = Math.min(months, MAX_MONTHS);
  } else if (
    typeof r['start'] === 'string' &&
    typeof r['end'] === 'string' &&
    DAY.test(r['start']) &&
    DAY.test(r['end'])
  ) {
    out.start = r['start'];
    out.end = r['end'];
  }
  return out;
}

export function readLabMemory(): LabMemory {
  try {
    const raw = globalThis.localStorage?.getItem(LAST_KEY);
    return raw ? clean(JSON.parse(raw)) : {};
  } catch {
    return {};
  }
}

/** The inputs of a run just started; a custom suite keeps the last named one. */
export interface RememberedInputs {
  classPath?: string;
  tickers?: string;
  universeId?: string;
  suite?: SuiteChoice;
  start?: string;
  end?: string;
}

export function rememberLabInputs(f: RememberedInputs, today = new Date()): void {
  const kept = readLabMemory();
  const next: LabMemory = { ...kept };
  if (f.classPath !== undefined) next.classPath = f.classPath;
  if (f.tickers !== undefined) next.tickers = f.tickers;
  if (f.universeId !== undefined) next.universeId = f.universeId;
  if (f.suite && f.suite !== 'custom') next.suite = f.suite;
  if (f.start && f.end) {
    delete next.months;
    delete next.start;
    delete next.end;
    Object.assign(next, memoryWindow(f.start, f.end, today));
  }
  try {
    globalThis.localStorage?.setItem(LAST_KEY, JSON.stringify(next));
  } catch {
    // Storage blocked: nothing is remembered, the defaults stay.
  }
}

/** Advanced open in this browser; the old "advanced" view choice counts as open. */
export function readAdvancedOpen(): boolean {
  try {
    const store = globalThis.localStorage;
    const kept = store?.getItem(ADVANCED_KEY);
    if (kept !== null && kept !== undefined) return kept === 'open';
    return store?.getItem(OLD_VIEW_KEY) === 'advanced';
  } catch {
    return false;
  }
}

export function writeAdvancedOpen(open: boolean): void {
  try {
    globalThis.localStorage?.setItem(ADVANCED_KEY, open ? 'open' : 'closed');
  } catch {
    // Storage blocked: the choice lasts for this visit only.
  }
}
