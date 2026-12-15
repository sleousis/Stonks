import type { MetricView, ScreenResult } from '../../api/models';

/** A spreadsheet reads text starting with one of these as a formula. */
const FORMULA_START = /^[=+\-@\t\r]/;
const PLAIN_NUMBER = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;

/**
 * One CSV cell: text that a spreadsheet would run as a formula gets a `'`
 * in front (the same rule as `stonks.core.csv_cells.escape_formula`), then
 * RFC 4180 quoting. A plain number is left as it is.
 */
export function csvCell(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return '';
  let text = typeof value === 'number' ? (Number.isFinite(value) ? String(value) : '') : value;
  if (FORMULA_START.test(text) && !PLAIN_NUMBER.test(text)) text = `'${text}`;
  return /[",\r\n']/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

/**
 * A screen's rows as CSV with every shown column (REQ-UNIV-SCR-18): the
 * instrument columns, then each metric in the result's order, with raw
 * values (a percent metric as a fraction, money in the result's base
 * currency, or the row's own when there is none).
 */
export function screenCsv(result: ScreenResult, metrics: readonly MetricView[]): string {
  const label = (id: string) => metrics.find((m) => m.id === id)?.label ?? id;
  const head = ['Ticker', 'Name', 'Sector', 'Exchange', 'Currency', ...result.metrics.map(label)];
  const lines = [head.map(csvCell).join(',')];
  for (const row of result.rows) {
    const cells = [
      row.ticker,
      row.name,
      row.sector,
      row.exchange,
      result.base_currency ?? row.currency,
      ...result.metrics.map((id) => row.values[id] ?? null),
    ];
    lines.push(cells.map(csvCell).join(','));
  }
  return `${lines.join('\r\n')}\r\n`;
}

/** `stonks-screen-<name>-<as of>.csv`, safe as a file name. */
export function screenFileName(name: string, asOf: string): string {
  const safe =
    name
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 60) || 'matches';
  return `stonks-screen-${safe}-${asOf}.csv`;
}
