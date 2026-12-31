import type { BlockValue } from '../../../api/models';
import {
  chartWords,
  limitChartWords,
  barsPerYear,
  figure,
  limitAt,
  passing,
  rowOfLimit,
  sameRow,
  setLimitAt,
  valueText,
} from './value-words';

describe('value words', () => {
  it('writes a figure the way a trader reads it', () => {
    expect(figure(1234.5678)).toBe('1,235');
    expect(figure(54.216)).toBe('54.22');
    expect(figure(0.0123456)).toBe('0.01235');
    expect(figure(0.5)).toBe('0.5');
    expect(figure(-3)).toMatch(/^[-−]3\.00$/);
  });

  it('says why a block has no value, and never a performance figure', () => {
    const warming: BlockValue = {
      id: 'sma50',
      kind: 'number',
      reason: 'warming_up',
      reason_text: { en: 'Warming up', el: 'Ζεσταίνεται' },
    };
    expect(valueText(warming)).toBe('Warming up');
    expect(valueText({ id: 'x', kind: 'yes_no', current: true })).toBe('Yes');
    expect(valueText({ id: 'x', kind: 'number', current: 31.2 })).toBe('31.20');
    expect(valueText({ id: 'x', not_used: true })).toBe('Not used');
    expect(valueText(undefined)).toBe('');
    expect(valueText({ id: 'names', kind: 'names', count: { yes: 20, of: 20 } })).toBe('20 stocks');
  });

  it('counts the days a limit passes and how often it starts to pass (REQ-FLOW-LIVE-12)', () => {
    const chart = [40, 25, 20, 35, 28, null, 50, 29];
    const p = passing(chart, '<', 30, 8);
    expect(p.days).toEqual([false, true, true, false, true, false, false, true]);
    expect(p.share).toBeCloseTo(4 / 7);
    // It starts to pass 3 times in 8 bars, a year of 8 bars here.
    expect(p.perYear).toBe(3);
  });

  it('counts the candles of a year from the days a chart covers', () => {
    expect(barsPerYear(['2025-01-02', '2025-01-03'], true)).toBe(252);
    const weeks = Array.from({ length: 105 }, (_, i) =>
      new Date(Date.UTC(2023, 0, 2 + 7 * i)).toISOString().slice(0, 10),
    );
    expect(Math.round(barsPerYear(weeks, false)!)).toBe(52);
    // A week of short candles says nothing about a year.
    expect(barsPerYear(['2025-01-02', '2025-01-02', '2025-01-08'], false)).toBeNull();
    expect(barsPerYear([], false)).toBeNull();
  });

  it('moves the limit of one condition and keeps every other one', () => {
    const set = {
      all: [
        ['rsi14', '<', 30],
        {
          any: [
            ['close', '>', 'sma50'],
            [10, '<', 'rsi14'],
          ],
        },
        { not: ['rsi14', '>', 70] },
      ],
    };
    expect(setLimitAt(set, 'all[0]', 25, false)).toEqual({
      all: [
        ['rsi14', '<', 25],
        {
          any: [
            ['close', '>', 'sma50'],
            [10, '<', 'rsi14'],
          ],
        },
        { not: ['rsi14', '>', 70] },
      ],
    });
    expect(setLimitAt(set, 'all[1][1]', 12, true)).toMatchObject({
      all: [
        ['rsi14', '<', 30],
        {
          any: [
            ['close', '>', 'sma50'],
            [12, '<', 'rsi14'],
          ],
        },
        {},
      ],
    });
    expect(setLimitAt(set, 'all[2]', 65, false)['all']).toContainEqual({
      not: ['rsi14', '>', 65],
    });
    expect(setLimitAt({ is: ['rsi14', '>', 55] }, 'is', 60, false)).toEqual({
      is: ['rsi14', '>', 60],
    });
    expect(set.all[0]).toEqual(['rsi14', '<', 30]);
    expect(limitAt(set, 'all[1][1]', true)).toBe(10);
    expect(limitAt(set, 'all[2]', false)).toBe(70);
    expect(limitAt(set, 'all[9]', false)).toBeNull();
  });

  it('knows whether a condition is still the one its chart was drawn for', () => {
    const block = {
      in: { left: 'rsi14', close: 'price' },
      set: { all: [['left', '<', 30], { not: [70, '<=', 'left'] }, ['close', '>', 'sma50']] },
    };
    const row = { path: 'all[0]', reads: 'rsi14', op: '<', limit: 30 };
    expect(sameRow(block, row)).toBe(true);
    // Another limit is still the same condition.
    expect(sameRow({ ...block, set: { all: [['left', '<', 12]] } }, row)).toBe(true);
    // A number on the left reads the other way round.
    const flipped = { path: 'all[1]', reads: 'rsi14', op: '>=', limit: 70, flipped: true };
    expect(sameRow(block, flipped)).toBe(true);
    // Another measure, another comparison, a gone row or two measures are not.
    expect(sameRow({ ...block, in: { left: 'sma50' } }, row)).toBe(false);
    expect(sameRow({ ...block, set: { all: [['left', '>', 30]] } }, row)).toBe(false);
    expect(sameRow({ ...block, set: { all: [] } }, row)).toBe(false);
    expect(sameRow(block, { path: 'all[2]', reads: 'price', op: '>', limit: 1 })).toBe(false);
  });

  it('finds the row a limit belongs to in the editor', () => {
    const rsi = ['rsi14', '<', 30];
    const set = { all: [rsi, { any: [rsi, rsi] }, { not: rsi }, { not: { any: [rsi, rsi] } }] };
    expect(rowOfLimit(set, 'all[0]')).toBe('rows.0');
    expect(rowOfLimit(set, 'all[1][1]')).toBe('rows.1.1');
    // "Is not" holds its condition one place deeper.
    expect(rowOfLimit(set, 'all[2]')).toBe('rows.2.0');
    expect(rowOfLimit(set, 'all[3][1]')).toBe('rows.3.0.1');
    // A rule of one condition, or of one "not", shows it as its first row.
    expect(rowOfLimit({ is: rsi }, 'is')).toBe('rows.0');
    expect(rowOfLimit({ not: { any: [rsi, rsi] } }, 'not[1]')).toBe('rows.0.1');
  });
});

describe('a small chart in one sentence (REQ-FLOW-A11Y-3)', () => {
  const chart = [null, 24, 78, 29, 41];
  const row = { path: 'all[0]', reads: 'rsi14', op: '<', limit: 30 };

  it('says the lowest, the highest and the last value, and how often the limit passed', () => {
    const limit = { value: 30, words: '30' };
    expect(limitChartWords(row, 'RSI', chart, limit, true)).toBe(
      'RSI was between 24.00 and 78.00, now 41.00, under 30 on 2 days.',
    );
    expect(limitChartWords({ ...row, op: '>=' }, 'RSI', chart, limit, false)).toBe(
      'RSI was between 24.00 and 78.00, now 41.00, at least 30 on 2 candles.',
    );
  });

  it('says a number chart and a yes or no chart beside a block', () => {
    expect(chartWords(chart, 'number')).toBe('On its chart: between 24.00 and 78.00, now 41.00.');
    expect(chartWords([null, true, false, true], 'yes_no')).toBe(
      'On its chart: yes 2 of the last 3 times.',
    );
  });

  it('says nothing when nothing is drawn', () => {
    expect(chartWords([null, 3], 'number')).toBe('');
    expect(chartWords([null], 'yes_no')).toBe('');
    expect(limitChartWords(row, 'RSI', [null], { value: 30, words: '30' }, true)).toBe('');
  });
});
