import type { BenchRowView } from '../../../../api/models';
import { defaultBasket } from '../factor-requests';
import { BENCH } from '../factor-test-fixtures';
import {
  type BenchForm,
  aheadText,
  benchErrors,
  benchOrder,
  benchTitle,
  benchYears,
  buildBench,
} from './bench-requests';

const FORM: BenchForm = {
  sets: ['classic', 'setups'],
  own: '',
  start: '2021-01-04',
  end: '2025-12-30',
  horizon: 21,
};
const NAMES = { ...defaultBasket(), universeId: 'sp40' };

describe('bench requests', () => {
  it('sends the sets, then each formula of your own once', () => {
    const own = ' $close / Ref($close, 7) - 1 \n\nroc_5\nroc_5';
    expect(buildBench({ ...FORM, own }, NAMES)).toEqual({
      factors: 'classic, setups, $close / Ref($close, 7) - 1, roc_5',
      start: '2021-01-04',
      end: '2025-12-30',
      horizon: 21,
      horizons: [1, 5, 21, 63],
      universe_id: 'sp40',
    });
  });

  it('asks for factors, names and a window', () => {
    expect(benchErrors(FORM, NAMES)).toEqual({});
    expect(benchErrors({ ...FORM, sets: [], own: '$close' }, NAMES)).toEqual({});
    const bad = benchErrors({ ...FORM, sets: [], end: '2020-01-01' }, defaultBasket());
    expect(Object.keys(bad).sort()).toEqual(['basket', 'end', 'sets']);
    const few = { ...defaultBasket(), kind: 'tickers' as const, tickers: 'AAA.US, BBB.US' };
    expect(benchErrors(FORM, few)['basket']).toContain('at least 10 tickers');
    const lines = Array.from({ length: 21 }, (_, i) => `Ref($close, ${i})`).join('\n');
    expect(benchErrors({ ...FORM, own: lines }, NAMES)['own']).toContain('20');
  });

  it('puts what worked first and the strongest of each kind on top', () => {
    expect(benchOrder(BENCH.rows ?? []).map((r) => r.factor_id)).toEqual([
      'mom_12_1',
      'low_vol_60',
      'dull',
      'duller',
      'f_own',
    ]);
    const none = [
      { label: 'n/a', factor_id: 'a' },
      { label: 'n/a', factor_id: 'b' },
    ] as BenchRowView[];
    expect(benchOrder(none).map((r) => r.factor_id)).toEqual(['a', 'b']);
    expect(benchYears(BENCH.rows ?? [])).toEqual([2023, 2024]);
  });

  it('names a comparison by its sets and keeps a formula whole', () => {
    expect(benchTitle('classic, Ref($close, 5), roc_5')).toBe(
      'Well-known signals, Ref($close, 5), roc_5',
    );
    expect(benchTitle('ranking{"a": 1}')).toBe('Factors with a ranking of yours');
    expect(aheadText(21)).toBe('1 month');
    expect(aheadText(10)).toBe('10 trading days');
  });
});
