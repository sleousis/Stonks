import { MISSING, activeFormat, browserFormat, moneyHidden } from '../../../core/format/format';

import { columnDigitsFor, formatCell, headerCurrency } from './cell-format';
import type { TableColumn } from './table-types';

interface Row {
  v: unknown;
  ccy?: string;
}

const col = (format?: TableColumn<Row>['format'], extra: Partial<TableColumn<Row>> = {}) =>
  ({ key: 'v', label: 'V', format, currency: () => 'USD', ...extra }) as TableColumn<Row>;
const cell = (value: unknown, c: TableColumn<Row>, ctx = {}) =>
  formatCell(value as never, c, { v: value }, ctx);

describe('formatCell', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-US', timeZone: 'UTC', dateStyle: 'iso' }));
  afterEach(() => {
    activeFormat.set(browserFormat());
    moneyHidden.set(false);
  });

  it('is the one dash for missing values', () => {
    for (const f of ['number', 'money', 'text', 'onOff', 'status', 'tags'] as const) {
      expect(cell(null, col(f)).text).toBe(MISSING);
      expect(cell('', col(f)).text).toBe(MISSING);
    }
  });

  it('keeps zero as a figure', () => {
    expect(cell(0, col('integer')).text).toBe('0');
  });

  it('formats numbers with the column precision', () => {
    expect(cell(2.1, col('number'), { digits: 2 }).text).toBe('2.10');
    expect(cell(3214, col('integer')).text).toBe('3,214');
    expect(cell(2.78049, col('ratio')).text).toBe('2.78x');
    expect(cell(3.7912, col('score')).text).toBe('3.79');
    expect(cell(-0.5, col('score')).text).toBe('-0.50');
  });

  it('writes money with the row currency, or bare when the header carries it', () => {
    const c = col('money', { currency: (r) => r.ccy });
    expect(formatCell(97.24, c, { v: 97.24, ccy: 'USD' }).text).toBe('$97.24');
    expect(formatCell(97.24, c, { v: 97.24, ccy: 'EUR' }).text).toBe('€97.24');
    expect(formatCell(97.24, c, { v: 97.24, ccy: 'USD' }, { headerCurrency: 'USD' }).text).toBe(
      '97.24',
    );
    expect(cell(-4.11, col('signedMoney')).text).toBe('-$4.11');
    expect(cell(4.11, col('signedMoney')).text).toBe('+$4.11');
  });

  it('masks money in privacy mode', () => {
    moneyHidden.set(true);
    expect(cell(97.24, col('money')).text).toBe('•••••');
    expect(cell(97.24, col('money'), { headerCurrency: 'USD' }).text).toBe('•••••');
  });

  it('writes percents from fractions with a sign and a tone', () => {
    expect(cell(0.003, col('signedPercent', { tone: true }), { digits: 2 })).toEqual(
      expect.objectContaining({ text: '+0.30%', tone: 'gain' }),
    );
    expect(cell(-0.0247, col('percent'), { digits: 2 }).text).toBe('-2.47%');
    expect(cell(0.25, col('percent')).text).toBe('25.00%');
  });

  it('signs a coloured figure, so colour is never alone (REQ-UX-DS-8)', () => {
    expect(cell(4.11, col('money', { tone: true }))).toEqual(
      expect.objectContaining({ text: '+$4.11', tone: 'gain' }),
    );
    expect(cell(0.25, col('percent', { tone: true })).text).toBe('+25.00%');
    expect(cell(0, col('money', { tone: true }))).toEqual(
      expect.objectContaining({ text: '$0.00', tone: '' }),
    );
  });

  it('writes prices and quantities without losing figures (REQ-UX-DATA-2)', () => {
    expect(cell(0.00001234, col('price')).text).toBe('$0.00001234');
    expect(cell(97.5, col('price'), { headerCurrency: 'USD' }).text).toBe('97.50');
    expect(cell(1234.5, col('money', { currency: () => 'JPY' })).text).toBe('¥1,235');
    expect(cell(1234.5, col('money'), { headerCurrency: 'USD' }).text).toBe('1,234.50');
    expect(cell(0.0001234, col('quantity')).text).toBe('0.0001234');
    expect(cell(1200, col('quantity')).text).toBe('1,200');
  });

  it('reads booleans as On and Off, or Yes and No', () => {
    expect(cell(true, col('onOff')).text).toBe('On');
    expect(cell(false, col('onOff')).text).toBe('Off');
    expect(cell(false, col('yesNo')).text).toBe('No');
    expect(cell(true, col()).text).toBe('Yes');
  });

  it('turns durations into words, never 0 ms', () => {
    expect(cell(0, col('duration')).text).toBe('Under 1 s');
    const c = col('duration', { duration: () => 65 * 60_000 });
    expect(formatCell('x', c, { v: 'x' }).text).toBe('1 h 5 min');
  });

  it('gives time ago with the full time for readers', () => {
    const now = new Date('2026-12-06T18:23:00Z');
    const out = cell('2026-12-06T18:22:00', col('ago'), { now });
    expect(out.text).toBe('1m ago');
    expect(out.title).toBe('2026-12-06 18:22');
    expect(out.aria).toBe('1 minute ago, 2026-12-06 18:22');
    expect(out.datetime).toBe('2026-12-06T18:22:00.000Z');
  });

  it('humanizes tags and status words', () => {
    expect(cell('breakout,range_breakout', col('tags')).tags).toEqual([
      'Breakout',
      'Range breakout',
    ]);
    const status = cell('working', col('status'));
    expect(status.text).toBe('Working');
    expect(cell('succeeded', col('status')).text).toBe('Done');
    const mapped = col('status', { status: () => ({ word: 'On trial', tone: 'info' }) });
    expect(formatCell('trial', mapped, { v: 'trial' }).text).toBe('On trial');
  });
});

describe('columnDigitsFor and headerCurrency', () => {
  it('picks one precision per number and percent column', () => {
    const rows = [{ v: 2.1 }, { v: 2.02 }, { v: 0.8 }];
    expect(columnDigitsFor(rows, col('number'))).toBe(2);
    expect(columnDigitsFor([{ v: 1 }, { v: 2 }], col('number'))).toBe(0);
    expect(columnDigitsFor([{ v: 0.25 }, { v: 0.5 }], col('percent'))).toBe(2);
    expect(columnDigitsFor([{ v: 0.0123 }, { v: 0.0124 }], col('percent'))).toBe(2);
    expect(columnDigitsFor(rows, col('number', { digits: 3 }))).toBe(3);
    expect(columnDigitsFor(rows, col('text'))).toBeNull();
  });

  it('puts the currency in the header when every row shares one', () => {
    const c = col('money', { currency: (r) => r.ccy });
    const both = [
      { v: 1, ccy: 'USD' },
      { v: 2, ccy: 'usd' },
    ];
    expect(headerCurrency(both, c)).toBe('USD');
    // one row's currency is unknown: the header claims nothing
    expect(headerCurrency([{ v: 1, ccy: 'USD' }, { v: 2 }], c)).toBeNull();
    expect(
      headerCurrency(
        [
          { v: 1, ccy: 'USD' },
          { v: 2, ccy: 'EUR' },
        ],
        c,
      ),
    ).toBeNull();
    expect(headerCurrency([], c)).toBeNull();
    expect(headerCurrency([{ v: 1 }], col('number'))).toBeNull();
  });
});
