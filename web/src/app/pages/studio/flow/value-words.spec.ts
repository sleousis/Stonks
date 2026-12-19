import type { BlockValue } from '../../../api/models';
import { figure, limitAt, passing, setLimitAt, valueText } from './value-words';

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
    expect(valueText({ id: 'names', kind: 'names', count: { yes: 20, of: 20 } })).toBe('20 names');
  });

  it('counts the days a limit passes and how often it starts to pass (REQ-FLOW-LIVE-12)', () => {
    const chart = [40, 25, 20, 35, 28, null, 50, 29];
    const p = passing(chart, '<', 30, 8);
    expect(p.days).toEqual([false, true, true, false, true, false, false, true]);
    expect(p.share).toBeCloseTo(4 / 7);
    // It starts to pass 3 times in 8 bars, a year of 8 bars here.
    expect(p.perYear).toBe(3);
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
});
