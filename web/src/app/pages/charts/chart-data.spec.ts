import type { ChartView } from '../../api/models';
import { formatDate } from '../../core/format/format';
import { newCandleWindow } from '../../shared/chart/chart-engine';
import {
  barRows,
  chartData,
  chartSummary,
  dayOf,
  freshness,
  monthsBefore,
  shareReturn,
  shownRange,
  sma,
  toCandles,
  toMarkers,
} from './chart-data';

function bar(day: string, close: number, open = close) {
  return {
    timestamp: `${day}T00:00:00`,
    open,
    high: Math.max(open, close) + 1,
    low: Math.min(open, close) - 1,
    close,
    adj_close: close,
    volume: 1000,
  };
}

const VIEW: ChartView = {
  data_as_of: null,
  ticker: 'UP.US',
  currency: 'USD',
  interval: '1d',
  truncated: false,
  portfolio_id: 'pf_1',
  bars: [
    bar('2026-03-02', 10),
    bar('2026-03-03', 11),
    bar('2026-03-04', 12, 12.5),
    bar('2026-03-05', 13),
    { ...bar('2026-03-06', 14), open: null },
  ],
  fills: [
    {
      filled_at: '2026-03-03T20:00:00Z',
      side: 'buy',
      quantity: 5,
      price: 11,
      ticker: 'AAA.US',
      order_client_id: 'o1',
      strategy_id: 'mom',
    },
    {
      filled_at: '2026-03-05T20:00:00Z',
      side: 'sell',
      quantity: -5,
      price: 13,
      ticker: 'AAA.US',
      order_client_id: 'o2',
      strategy_id: 'mom',
    },
    {
      filled_at: '2026-01-05T20:00:00Z',
      side: 'buy',
      quantity: 1,
      price: 9,
      ticker: 'AAA.US',
      order_client_id: 'o0',
      strategy_id: null,
    },
  ],
  signals: [
    { as_of: '2026-03-04', strategy_id: 'mom', kind: 'entry', strength: 0.4, reason: 'up' },
    { as_of: '2026-03-05', strategy_id: 'mom', kind: 'decrease', strength: null, reason: null },
  ],
};

/** The same ticker with two older sessions, more than three months before the last candle. */
const LONG: ChartView = {
  ...VIEW,
  bars: [bar('2025-12-03', 8), bar('2025-12-04', 9), ...VIEW.bars],
};

describe('chart data', () => {
  it('averages over a window and waits until it is full', () => {
    expect(sma([1, 2, 3, 4], 2)).toEqual([null, 1.5, 2.5, 3.5]);
    expect(sma([5], 3)).toEqual([null]);
  });

  it('keys daily candles on the day and skips bars without a full OHLC', () => {
    const candles = toCandles(VIEW);
    expect(candles.map((c) => c.time)).toEqual([
      '2026-03-02',
      '2026-03-03',
      '2026-03-04',
      '2026-03-05',
    ]);
    expect(dayOf('2026-03-05T20:00:00Z')).toBe('2026-03-05');
    const hourly = toCandles({ ...VIEW, interval: '1h' });
    expect(hourly[0].time).toBe('2026-03-02T00:00:00');
  });

  it('marks fills B and S and signals as dots, only on the shown bars', () => {
    const shown = new Set(['2026-03-03', '2026-03-04', '2026-03-05']);
    const marks = toMarkers(VIEW.fills, VIEW.signals, shown, { fills: true, signals: true });
    expect(marks).toEqual([
      { time: '2026-03-03', kind: 'buy', text: 'B' },
      { time: '2026-03-05', kind: 'sell', text: 'S' },
      { time: '2026-03-04', kind: 'entry', text: '' },
      { time: '2026-03-05', kind: 'change', text: '' },
    ]);
    expect(toMarkers(VIEW.fills, VIEW.signals, shown, { fills: false, signals: false })).toEqual(
      [],
    );
  });

  it('draws the chosen range with the averages over the warm-up bars', () => {
    const data = chartData(LONG, {
      months: 3,
      averages: [2],
      fills: true,
      signals: false,
      volume: false,
    });
    // Three months back is 5 December, a Friday without a bar: from the close before it.
    expect(data.candles.map((c) => c.time)).toEqual([
      '2025-12-04',
      '2026-03-02',
      '2026-03-03',
      '2026-03-04',
      '2026-03-05',
    ]);
    expect(data.showVolume).toBe(false);
    expect(data.overlays).toEqual([]); // no MA 2 on offer
    const withMa = chartData(VIEW, {
      months: null,
      averages: [20],
      fills: true,
      signals: true,
      volume: true,
    });
    expect(withMa.overlays[0].id).toBe('ma20');
    expect(withMa.overlays[0].points).toEqual([]); // fewer than 20 bars
    expect(withMa.markers.map((m) => m.kind)).toEqual(['buy', 'sell', 'entry', 'change']);
  });

  it('keeps the oldest bars of a long history for the averages, so they start on the first candle', () => {
    const day = (i: number) => new Date(Date.UTC(2010, 0, 1 + i)).toISOString().slice(0, 10);
    const old = { ...VIEW, bars: Array.from({ length: 4_999 }, (_, i) => bar(day(i), 10)) };
    const opts = { months: null, fills: false, signals: false, volume: false };
    const data = chartData(old, { ...opts, averages: [200] });
    expect(data.candles.length).toBe(4_800);
    expect(data.overlays[0].points[0].time).toBe(data.candles[0].time);
  });

  it('keeps the zoom when a toggle rebuilds the same bars, and fits new ones', () => {
    const opts = { months: null, averages: [], fills: true, signals: true, volume: true };
    const before = chartData(LONG, opts).candles;
    expect(newCandleWindow(before, chartData(LONG, { ...opts, volume: false }).candles)).toBe(
      false,
    );
    expect(newCandleWindow(before, chartData(LONG, { ...opts, averages: [20] }).candles)).toBe(
      false,
    );
    expect(newCandleWindow(before, chartData(LONG, { ...opts, months: 3 }).candles)).toBe(true);
    expect(newCandleWindow([], before)).toBe(true);
  });

  it('sums the chart up in a sentence', () => {
    const data = chartData(VIEW, {
      months: null,
      averages: [],
      fills: true,
      signals: true,
      volume: true,
    });
    const text = chartSummary('UP.US', VIEW, data);
    expect(text).toContain('UP.US closed at $13.00');
    expect(text).toContain('+30.00%');
    expect(text).toContain('2 of your fills and 2 strategy signals');
    expect(chartSummary('X', VIEW, { ...data, candles: [] })).toBe(
      'No prices for X in this range.',
    );
  });

  it('draws live fills in brass and paper fills in the usual colours (MKT-5)', () => {
    const opts = { months: null, averages: [], fills: true, signals: true, volume: true };
    const paper = chartData({ ...VIEW, trading: 'paper' }, opts).markers;
    expect(paper.some((m) => m.live)).toBe(false);
    const live = chartData({ ...VIEW, trading: 'live' }, opts).markers;
    const fills = live.filter((m) => m.kind === 'buy' || m.kind === 'sell');
    expect(fills.length).toBe(2);
    expect(fills.every((m) => m.live)).toBe(true);
    // Signals are research, never money.
    expect(live.filter((m) => m.kind !== 'buy' && m.kind !== 'sell').some((m) => m.live)).toBe(
      false,
    );
  });

  it('states the newest bar, and says stale when its market has closed since (MKT-8)', () => {
    const d = formatDate;
    expect(freshness(VIEW)).toEqual({ text: `Newest bar ${d('2026-03-06')}.`, stale: false });
    const stale = freshness({ ...VIEW, stale: true, last_session: '2026-03-10' });
    expect(stale?.stale).toBe(true);
    expect(stale?.text).toBe(
      `Stale: the newest bar is ${d('2026-03-06')}, but its market last closed on ${d('2026-03-10')}.`,
    );
    const gone = freshness({ ...VIEW, delisted: true, delisted_on: '2026-03-09' });
    expect(gone).toEqual({
      text: `Newest bar ${d('2026-03-06')}. Delisted on ${d('2026-03-09')}, so no bars come after it.`,
      stale: false,
    });
    expect(freshness({ ...VIEW, bars: [] })).toBeNull();
  });

  it('lists the shown bars newest first for the table (MKT-12)', () => {
    const data = chartData(VIEW, {
      months: null,
      averages: [],
      fills: false,
      signals: false,
      volume: true,
    });
    expect(barRows(data).map((c) => c.time)).toEqual([
      '2026-03-05',
      '2026-03-04',
      '2026-03-03',
      '2026-03-02',
    ]);
  });

  it('goes back whole calendar months, to the last day of a shorter one', () => {
    expect(monthsBefore('2026-03-05', 12)).toBe('2025-03-05');
    expect(monthsBefore('2026-05-31', 3)).toBe('2026-02-28');
    expect(monthsBefore('2026-01-15', 3)).toBe('2025-10-15');
  });

  it('counts a dividend and a split in what a share made (U-23)', () => {
    // By hand: 10.00 falls to 9.60 after a 0.50 dividend. The adjusted first
    // close is 10 x (1 - 0.50/10) = 9.50, so 9.60 / 9.50 - 1 = +1.05%, where
    // the raw closes say -4%.
    const dividend: ChartView = {
      ...VIEW,
      bars: [{ ...bar('2026-03-02', 10), adj_close: 9.5 }, bar('2026-03-03', 9.6)],
    };
    expect(shareReturn(dividend, '2026-03-02', '2026-03-03')).toBeCloseTo(0.010526, 6);
    // 2 for 1: 100.00 becomes 53.00 a share, so two shares are 106.00: +6%, not -47%.
    const split: ChartView = {
      ...VIEW,
      bars: [{ ...bar('2026-03-02', 100), adj_close: 50 }, bar('2026-03-03', 53)],
    };
    expect(shareReturn(split, '2026-03-02', '2026-03-03')).toBeCloseTo(0.06, 10);
    expect(shareReturn(split, '2025-01-01', '2026-03-03')).toBeNull();
    // The screen reader's sentence says the same figure.
    const all = { months: null, averages: [], fills: true, signals: true, volume: true };
    expect(chartSummary('UP.US', split, chartData(split, all))).toContain('+6.00%');
  });

  it('knows a history shorter than the range from a whole one', () => {
    const all = { months: 3, averages: [], fills: true, signals: true, volume: true };
    expect(shownRange(chartData(LONG, all), 3)).toEqual({
      start: '2025-12-04',
      whole: true,
    });
    expect(shownRange(chartData(VIEW, all), 3)).toEqual({
      start: '2026-03-02',
      whole: false,
    });
  });
});
