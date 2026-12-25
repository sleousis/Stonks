import type { MetricView, ScreenResult } from '../../api/models';
import { csvCell, screenCsv, screenFileName } from './screen-export';

const METRICS: MetricView[] = [
  { id: 'price', label: 'Price', group: 'price', unit: 'money', description: '' },
  { id: 'return_12m', label: 'Return 12 months', group: 'price', unit: 'percent', description: '' },
];

function result(over: Partial<ScreenResult> = {}): ScreenResult {
  return {
    as_of: '2024-12-31',
    candidates: 2,
    matched: 2,
    truncated: false,
    metrics: ['price', 'return_12m'],
    rows: [
      {
        ticker: 'AAA.US',
        name: '=HYPERLINK("http://x")',
        sector: 'Tech',
        exchange: 'NYSE',
        currency: 'USD',
        values: { price: 20, return_12m: -0.25 },
      },
      {
        ticker: 'BBB.US',
        name: 'Bbb, Inc',
        sector: null,
        exchange: null,
        currency: null,
        values: { price: null, return_12m: 0.1 },
      },
    ],
    ...over,
  } as ScreenResult;
}

describe('screen export', () => {
  it('escapes formula cells and leaves plain numbers alone', () => {
    expect(csvCell('=SUM(A1)')).toBe(`"'=SUM(A1)"`);
    expect(csvCell('@cmd')).toBe(`"'@cmd"`);
    expect(csvCell('+x')).toBe(`"'+x"`);
    expect(csvCell('-12.5')).toBe('-12.5');
    expect(csvCell(-0.25)).toBe('-0.25');
    expect(csvCell(null)).toBe('');
    expect(csvCell('a "b", c')).toBe('"a ""b"", c"');
  });

  it('writes every shown column with raw values', () => {
    const lines = screenCsv(result(), METRICS).trimEnd().split('\r\n');
    expect(lines[0]).toBe('Ticker,Name,Sector,Exchange,Currency,Price,Return 12 months');
    expect(lines[1]).toBe(`AAA.US,"'=HYPERLINK(""http://x"")",Tech,NYSE,USD,20,-0.25`);
    expect(lines[2]).toBe('BBB.US,"Bbb, Inc",,,,,0.1');
  });

  it('names money in the base currency when the screen has one', () => {
    const lines = screenCsv(result({ base_currency: 'EUR' }), METRICS).split('\r\n');
    expect(lines[1]).toContain(',EUR,');
    expect(lines[2]).toContain(',EUR,');
  });

  it('makes a safe file name', () => {
    expect(screenFileName('Cheap / Dividend payers!', '2024-12-31')).toBe(
      'stonks-screen-cheap-dividend-payers-2024-12-31.csv',
    );
    expect(screenFileName('', '2024-12-31')).toBe('stonks-screen-matches-2024-12-31.csv');
  });
});
