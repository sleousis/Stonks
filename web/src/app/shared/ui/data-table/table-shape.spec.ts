import {
  allZero,
  constantColumns,
  facetCounts,
  filterRows,
  isSearchable,
  priorityFor,
} from './table-shape';
import type { TableColumn } from './table-types';

interface Row {
  name: string;
  interval: string;
  status: string;
  orders: number | null;
  note: string | null;
}

const ROWS: Row[] = [
  { name: 'Apple', interval: '1d', status: 'done', orders: 0, note: null },
  { name: 'Microsoft', interval: '1d', status: 'failed', orders: 0, note: null },
  { name: 'Nvidia', interval: '1d', status: 'done', orders: null, note: '' },
];
const COLS: TableColumn<Row>[] = [
  { key: 'name', label: 'Name' },
  { key: 'interval', label: 'Interval' },
  { key: 'status', label: 'Status', format: 'status', facet: true },
  { key: 'orders', label: 'Orders', format: 'integer', measure: true },
  { key: 'note', label: 'Note' },
];

describe('constantColumns', () => {
  it('hoists a column with one value in every row and drops an empty one', () => {
    const out = constantColumns(ROWS, COLS);
    expect(out.hoisted.map((c) => c.key)).toEqual(['interval']);
    expect(out.dropped.map((c) => c.key)).toEqual(['note']);
  });

  it('keeps an empty column when a row says why it has no value', () => {
    const cols = COLS.map((c) =>
      c.key === 'note' ? { ...c, keepEmpty: (r: Row) => r.name === 'Nvidia' } : c,
    );
    expect(constantColumns(ROWS, cols).dropped).toEqual([]);
    const none = cols.map((c) => (c.keepEmpty ? { ...c, keepEmpty: () => false } : c));
    expect(constantColumns(ROWS, none).dropped.map((c) => c.key)).toEqual(['note']);
  });

  it('never hoists the title or a hoist never column', () => {
    const same = ROWS.map((r) => ({ ...r, name: 'Apple' }));
    const cols = COLS.map((c) => (c.key === 'interval' ? { ...c, hoist: 'never' as const } : c));
    const out = constantColumns(same, cols);
    expect(out.hoisted.map((c) => c.key)).toEqual([]);
  });

  it('does nothing under 3 rows', () => {
    const out = constantColumns(ROWS.slice(0, 2), COLS);
    expect(out.hoisted).toEqual([]);
    expect(out.dropped).toEqual([]);
  });

  it('leaves alone a column the rows do not hold (a cell template)', () => {
    const cols: TableColumn<Row>[] = [...COLS, { key: 'actions', label: 'Actions' }];
    const out = constantColumns(ROWS, cols);
    expect(out.dropped.map((c) => c.key)).toEqual(['note']);
  });

  it('compares a date column by the day it shows', () => {
    const rows = ROWS.map((r, i) => ({ ...r, note: `2026-12-01T10:0${i}:00Z` }));
    const cols = COLS.map((c) => (c.key === 'note' ? { ...c, format: 'date' as const } : c));
    expect(constantColumns(rows, cols).hoisted.map((c) => c.key)).toContain('note');
  });

  it('treats 0 as a value, not empty', () => {
    const rows = ROWS.map((r) => ({ ...r, orders: 0 }));
    const cols = COLS.map((c) => (c.key === 'orders' ? { ...c, measure: false } : c));
    const out = constantColumns(rows, cols);
    expect(out.hoisted.map((c) => c.key)).toContain('orders');
    expect(out.dropped.map((c) => c.key)).not.toContain('orders');
  });

  it('never hoists a status or a measure: their sameness is news', () => {
    const rows = ROWS.map((r) => ({ ...r, status: 'done', orders: 0 }));
    const out = constantColumns(rows, COLS);
    expect(out.hoisted.map((c) => c.key)).toEqual(['interval']);
  });

  it('drops a decision column that is empty in every row, but never the title', () => {
    const cols: TableColumn<Row>[] = COLS.map((c) =>
      c.key === 'note' ? { ...c, priority: 1 as const } : c,
    );
    const out = constantColumns(ROWS, cols);
    expect(out.dropped.map((c) => c.key)).toEqual(['note']);
    const blank = ROWS.map((r) => ({ ...r, name: '' }));
    expect(constantColumns(blank, COLS).dropped.map((c) => c.key)).not.toContain('name');
  });
});

describe('allZero', () => {
  it('is true when every measure is zero or missing', () => {
    expect(allZero(ROWS, COLS)).toBe(true);
    expect(allZero([{ ...ROWS[0], orders: 2 }, ...ROWS.slice(1)], COLS)).toBe(false);
  });

  it('is false without rows or measures', () => {
    expect(allZero([], COLS)).toBe(false);
    expect(
      allZero(
        ROWS,
        COLS.filter((c) => !c.measure),
      ),
    ).toBe(false);
  });
});

describe('filterRows and facets', () => {
  it('matches the query on searchable columns, any case', () => {
    expect(filterRows(ROWS, COLS, 'micro', {}).map((r) => r.name)).toEqual(['Microsoft']);
    expect(filterRows(ROWS, COLS, '', {})).toHaveLength(3);
  });

  it('keeps rows whose facet value matches', () => {
    expect(filterRows(ROWS, COLS, '', { status: 'done' }).map((r) => r.name)).toEqual([
      'Apple',
      'Nvidia',
    ]);
    expect(filterRows(ROWS, COLS, 'nv', { status: 'done' }).map((r) => r.name)).toEqual(['Nvidia']);
  });

  it('counts each facet value', () => {
    expect(facetCounts(ROWS, COLS[2])).toEqual([
      { value: 'done', count: 2 },
      { value: 'failed', count: 1 },
    ]);
  });

  it('searches text, ticker and tags columns by default', () => {
    expect(isSearchable(COLS[0])).toBe(true);
    expect(isSearchable(COLS[3])).toBe(false);
    expect(isSearchable({ key: 't', label: 'T', format: 'ticker' })).toBe(true);
    expect(isSearchable({ key: 'n', label: 'N', format: 'number', searchable: true })).toBe(true);
  });
});

describe('priorityFor', () => {
  it('makes the first column and the phone title decide', () => {
    expect(priorityFor(COLS[0], 0)).toBe(1);
    expect(priorityFor({ key: 'x', label: 'X', mobile: 'title' }, 3)).toBe(1);
    expect(priorityFor(COLS[1], 1)).toBe(2);
    expect(priorityFor({ ...COLS[1], priority: 3 }, 1)).toBe(3);
  });
});
