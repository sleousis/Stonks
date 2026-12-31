import type { PeriodStatsView, RankTestView } from '../../../api/models';
import { defaultBasket } from '../factors/factor-requests';
import {
  barLayout,
  bucketRows,
  buildRankTest,
  rankTestErrors,
  reading,
} from './rank-test-requests';

const stats = (period: PeriodStatsView['period'], excess: number | null): PeriodStatsView => ({
  period,
  start: '2020-01-01',
  end: '2024-12-31',
  yearly_return: 0.1,
  excess_universe: excess,
});
const bucket = (n: number, first: number | null, second: number | null) => ({
  bucket: n,
  periods: [stats('whole', 0.01), stats('first_half', first), stats('second_half', second)],
});
const result = (top: number, ...buckets: ReturnType<typeof bucket>[]): RankTestView => ({
  status: 'ok',
  n_buckets: buckets.length,
  n_decisions: 12,
  top_bucket: top,
  buckets,
});

describe('rank test', () => {
  const form = { start: '2020-01-01', end: '2024-12-31', buckets: 10 as const, every: 21 };

  it('asks for a universe or tickers and a window that ends after it starts', () => {
    const errors = rankTestErrors({ ...form, end: '2019-01-01' }, defaultBasket());
    expect(Object.keys(errors)).toEqual(['basket', 'end']);
    const basket = { ...defaultBasket(), universeId: 'sp500' };
    expect(rankTestErrors(form, basket)).toEqual({});
    expect(buildRankTest('rks_1@2', form, basket)).toEqual({
      factor: 'rks_1@2',
      start: '2020-01-01',
      end: '2024-12-31',
      n_buckets: 10,
      every_bars: 21,
      universe_id: 'sp500',
    });
  });

  it('puts the best names first whichever bucket holds them', () => {
    const high = result(2, bucket(1, -0.1, -0.1), bucket(2, 0.1, 0.2));
    expect(bucketRows(high)[0].first!.excess_universe).toBe(0.1);
    const low = result(1, bucket(1, 0.3, 0.2), bucket(2, 0, 0));
    expect(bucketRows(low)[0].first!.excess_universe).toBe(0.3);
  });

  it('reads both halves, never only the whole window', () => {
    expect(reading(result(1, bucket(1, 0.1, 0.1)))).toBe('both');
    expect(reading(result(1, bucket(1, 0.3, -0.1)))).toBe('one');
    expect(reading(result(1, bucket(1, -0.3, -0.1)))).toBe('none');
    expect(reading(result(1, bucket(1, 0.3, null)))).toBe('unknown');
    expect(reading({ buckets: [], top_bucket: 0 })).toBe('unknown');
  });

  it('draws the bars around one zero', () => {
    expect(barLayout([0.1, -0.1, null])).toEqual([
      { offset: 50, width: 50 },
      { offset: 0, width: 50 },
      { offset: 0, width: 0 },
    ]);
    expect(barLayout([0, 0])[0].width).toBe(0);
  });
});
