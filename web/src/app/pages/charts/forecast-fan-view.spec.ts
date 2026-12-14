import type { ForecastFanView } from '../../api/models';
import { FAN_HEIGHT, fanGeometry, fanSummary } from './forecast-fan-view';

const FAN: ForecastFanView = {
  data_as_of: '2026-12-04',
  ticker: 'UP.US',
  model: 'ets',
  description: 'x',
  cutoff: null,
  research_only: true,
  last_time: '2026-12-04',
  last_close: 100,
  horizon: 2,
  levels: [0.1, 0.3, 0.5, 0.7, 0.9],
  steps: [
    { step: 1, time: '2026-12-07', quantiles: [95, 98, 100, 102, 105] },
    { step: 2, time: '2026-12-08', quantiles: [90, 96, 101, 104, 110] },
  ],
};

describe('forecast fan geometry', () => {
  it('spans the lowest and highest quantile and starts at the last close', () => {
    const g = fanGeometry(FAN)!;
    expect(g.low).toBe(90);
    expect(g.high).toBe(110);
    expect(g.median.startsWith('M8,')).toBe(true);
    expect(g.outer.endsWith('Z')).toBe(true);
    const ys = g.outer.match(/,([\d.]+)/g)!.map((m) => Number(m.slice(1)));
    for (const y of ys) {
      expect(y).toBeGreaterThanOrEqual(0);
      expect(y).toBeLessThanOrEqual(FAN_HEIGHT);
    }
  });

  it('says the range in words', () => {
    expect(fanSummary(FAN)).toContain('between 90 and 110');
    expect(fanSummary(FAN)).toContain('80%');
  });

  it('draws nothing without steps', () => {
    expect(fanGeometry({ ...FAN, steps: [] })).toBeNull();
  });
});
