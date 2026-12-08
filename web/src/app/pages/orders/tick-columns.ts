import type { TickRun, TickSummary } from '../../api/models';
import { parseInstant } from '../../core/format/format';
import { msg, t as tr } from '../../core/i18n/translate';
import type { TableColumn } from '../../shared/ui/data-table/table-types';
import { tickMode } from './tick-mode';
import { tickOutcome, tickStatusLabel } from './tick-summary';

/** The trading day a run was for; rows from before the server kept it read by start time. */
export function tickTitle(t: TickRun): string {
  return t.as_of ?? t.started_at;
}

/**
 * Orders or fills of a run: 0 once the run has a summary (a run that placed
 * nothing placed 0, not "not available"), null while it has none.
 */
export function tickCount(t: TickRun, key: 'orders_placed' | 'fills'): number | null {
  if (!t.summary) return null;
  const n = (t.summary as TickSummary)[key];
  return typeof n === 'number' ? n : 0;
}

/** Older runs kept no summary: say so instead of a bare dash. */
function notRecorded(t: TickRun): string | null {
  return t.summary ? null : tr('Not recorded');
}

/** "Dry run", "PAPER" or "LIVE", as the row's stamp reads; null for old runs. */
export function modeWord(t: TickRun): string | null {
  const mode = tickMode(t.summary);
  if (mode === 'dry') return tr('Dry run');
  if (mode === 'live') return tr('LIVE');
  return mode === 'paper' ? tr('PAPER') : null;
}

/** How long a run took in milliseconds; null while it runs. */
export function tickMs(t: TickRun): number | null {
  const a = parseInstant(t.started_at);
  const b = parseInstant(t.finished_at);
  return a && b ? Math.max(0, b.getTime() - a.getTime()) : null;
}

/**
 * Trading runs: the day, how it went and what it placed decide; when it
 * ran, where the orders went and how long it took support. A column that
 * reads the same on every run ("Done", "PAPER") shows once above.
 */
export const TICK_COLUMNS: TableColumn<TickRun>[] = [
  // m4: the trading day it was for comes first, the time it ran second.
  {
    key: 'as_of',
    label: msg('Trading day'),
    mobile: 'title',
    priority: 1,
    hoist: 'never',
    value: tickTitle,
  },
  {
    key: 'status',
    label: msg('Status'),
    mobile: 'inline',
    // A failed run must stay a red cell where the trader always looks.
    hoist: 'never',
    value: (t) => tickStatusLabel(t.status),
  },
  {
    key: 'outcome',
    label: msg('Result'),
    mobile: 'show',
    value: (t) => {
      const text = tickOutcome(t.summary).text;
      return text === '–' ? null : text;
    },
    missing: notRecorded,
  },
  {
    key: 'orders',
    label: msg('Orders'),
    format: 'integer',
    mobile: 'figure',
    measure: true,
    value: (t) => tickCount(t, 'orders_placed'),
    missing: notRecorded,
  },
  {
    key: 'fills',
    label: msg('Fills'),
    format: 'integer',
    measure: true,
    value: (t) => tickCount(t, 'fills'),
    missing: notRecorded,
  },
  // Dry run, PAPER or LIVE: whether the run sent anything, and where (F69).
  { key: 'mode', label: msg('Ran as'), mobile: 'inline', value: (t) => modeWord(t) },
  { key: 'started_at', label: msg('Ran at'), format: 'datetime', mobile: 'hide' },
  {
    key: 'duration',
    label: msg('Took'),
    format: 'duration',
    mobile: 'hide',
    value: tickMs,
    duration: tickMs,
  },
];
