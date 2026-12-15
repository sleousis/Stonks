import type { ChartView } from '../../api/models';
import {
  CHART_PAD_DAYS,
  tradeChartData,
  tradeChartSummary,
  tradeWindow,
} from './journal-trade-chart';
import { detail, leg } from './journal.fixtures';

function bar(day: string, close: number) {
  return {
    timestamp: `${day}T00:00:00`,
    open: close,
    high: close + 1,
    low: close - 1,
    close,
    volume: 1000,
  };
}

function view(days: string[]): ChartView {
  return {
    ticker: 'AAPL.US',
    interval: '1d',
    bars: days.map((d, i) => bar(d, 100 + i)),
    truncated: false,
    portfolio_id: null,
    fills: [],
    signals: [],
  } as unknown as ChartView;
}

const DAYS = ['2026-03-02', '2026-03-03', '2026-03-04', '2026-03-05', '2026-03-06'];

describe('the trade chart (REQ-BOOKS-JRN-15)', () => {
  it('marks the entry and the exit and draws the first stop while held', () => {
    const data = tradeChartData(view(DAYS), detail());
    expect(data.candles.length).toBe(5);
    expect(data.markers).toEqual([
      { time: '2026-03-02', kind: 'buy', text: 'B' },
      { time: '2026-03-05', kind: 'sell', text: 'S' },
    ]);
    const [stop] = data.overlays;
    expect(stop.id).toBe('stop');
    expect(stop.dashed).toBe(true);
    expect(stop.points.map((p) => p.time)).toEqual(DAYS.slice(0, 4));
    expect(stop.points.every((p) => p.value === 95)).toBe(true);
  });

  it('marks a short the other way round and each partial exit', () => {
    const trade = detail({
      side: 'short',
      legs: [
        leg({ side: 'short', exit_at: '2026-03-03T15:00:00Z', stop_price: null }),
        leg({ leg_id: '7.2', side: 'short', exit_at: '2026-03-05T15:00:00Z', stop_price: null }),
      ],
    });
    const data = tradeChartData(view(DAYS), trade);
    expect(data.markers.map((m) => `${m.time} ${m.text}`)).toEqual([
      '2026-03-02 S',
      '2026-03-03 B',
      '2026-03-05 B',
    ]);
    expect(data.overlays).toEqual([]);
  });

  it('asks for the trade with a few days either side, never past today', () => {
    expect(tradeWindow(detail(), '2026-12-01')).toEqual({
      start: '2026-02-20',
      end: '2026-03-15',
    });
    expect(CHART_PAD_DAYS).toBe(10);
    const open = detail({ legs: [leg({ exit_at: null, is_open: true })] });
    expect(tradeWindow(open, '2026-03-09').end).toBe('2026-03-09');
  });

  it('says what the chart shows in words', () => {
    expect(tradeChartSummary(detail())).toBe(
      'Long AAPL.US from 2026-03-02 to 2026-03-05. In at $100.00, out at $110.00. First stop $95.00.',
    );
  });
});
