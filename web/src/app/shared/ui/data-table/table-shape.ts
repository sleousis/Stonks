// Pure helpers about a table's rows as a whole: what is the same in every
// row, whether every measure is zero, and filtering.

import { formatDate } from '../../../core/format/format';
import { fold } from '../../../core/i18n/fold';
import { isMissing, rawValue } from './cell-format';
import type { TableColumn } from './table-types';

/** Same-for-every-row needs at least this many rows to mean anything. */
export const HOIST_MIN_ROWS = 3;

export function priorityFor<T>(col: TableColumn<T>, index: number): 1 | 2 | 3 {
  if (col.priority) return col.priority;
  return index === 0 || col.mobile === 'title' ? 1 : 2;
}

/** A column the rows really hold: it has an accessor or the row has the key. */
function holdsValue<T>(rows: readonly T[], col: TableColumn<T>): boolean {
  if (col.value) return true;
  return rows.some((r) => Object.prototype.hasOwnProperty.call(r, col.key));
}

function sameKey(value: unknown): string {
  return typeof value === 'number' ? String(value) : JSON.stringify(value);
}

/**
 * Columns that are the same in every row (`hoisted`, shown once above the
 * table) or empty in every row (`dropped` without mention). Computed on the
 * full row set; never the title, and never under 3 rows. Only reference
 * facts hoist: not decision columns, statuses, measures or `hoist: 'never'`.
 */
export function constantColumns<T>(
  rows: readonly T[],
  cols: readonly TableColumn<T>[],
  min = HOIST_MIN_ROWS,
): { hoisted: TableColumn<T>[]; dropped: TableColumn<T>[] } {
  const hoisted: TableColumn<T>[] = [];
  const dropped: TableColumn<T>[] = [];
  if (rows.length < min) return { hoisted, dropped };
  cols.forEach((col, i) => {
    // The row's name never moves. A decision column, a `hoist: 'never'`
    // column, a status or a measure (sameness there is news) can still be
    // dropped when empty in every row, but never hoisted.
    if (i === 0 || col.mobile === 'title') return;
    if (!holdsValue(rows, col)) return;
    const canHoist =
      priorityFor(col, i) !== 1 && col.hoist !== 'never' && col.format !== 'status' && !col.measure;
    // A date column compares the day it shows, not the instant behind it.
    const values = rows.map((r) => {
      const v = rawValue(r, col);
      return col.format === 'date' && !isMissing(v) ? formatDate(String(v)) : v;
    });
    if (values.every(isMissing)) {
      if (!col.keepEmpty || !rows.some(col.keepEmpty)) dropped.push(col);
      return;
    }
    const first = sameKey(values[0]);
    if (canHoist && !isMissing(values[0]) && values.every((v) => sameKey(v) === first)) {
      hoisted.push(col);
    }
  });
  return { hoisted, dropped };
}

/** True when the table has measure columns and every one is 0 or missing in every row. */
export function allZero<T>(rows: readonly T[], cols: readonly TableColumn<T>[]): boolean {
  const measures = cols.filter((c) => c.measure);
  if (!rows.length || !measures.length) return false;
  return rows.every((r) =>
    measures.every((c) => {
      const v = rawValue(r, c);
      return isMissing(v) || v === 0;
    }),
  );
}

export function isSearchable<T>(col: TableColumn<T>): boolean {
  if (col.searchable !== undefined) return col.searchable;
  return !col.format || col.format === 'text' || col.format === 'ticker' || col.format === 'tags';
}

/** Rows matching the text query (on searchable columns) and every chosen facet. */
export function filterRows<T>(
  rows: readonly T[],
  cols: readonly TableColumn<T>[],
  query: string,
  facets: Readonly<Record<string, string>>,
): readonly T[] {
  const q = fold(query.trim());
  const searchable = cols.filter(isSearchable);
  const chosen = Object.entries(facets).filter(([, v]) => v !== '' && v != null);
  if (!q && !chosen.length) return rows;
  const byKey = new Map(cols.map((c) => [c.key, c]));
  return rows.filter((r) => {
    for (const [key, want] of chosen) {
      const col = byKey.get(key);
      if (col && String(rawValue(r, col) ?? '') !== want) return false;
    }
    if (!q) return true;
    return searchable.some((c) => {
      const v = rawValue(r, c);
      const text = c.display && !isMissing(v) ? c.display(r) : v;
      return !isMissing(text) && fold(String(text)).includes(q);
    });
  });
}

/** Each value of a facet column with its row count, in A to Z order. */
export function facetCounts<T>(
  rows: readonly T[],
  col: TableColumn<T>,
): { value: string; count: number }[] {
  const counts = new Map<string, number>();
  for (const r of rows) {
    const v = rawValue(r, col);
    if (isMissing(v)) continue;
    const key = String(v);
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return [...counts.entries()]
    .sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }))
    .map(([value, count]) => ({ value, count }));
}
