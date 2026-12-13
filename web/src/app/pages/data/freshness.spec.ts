import {
  FRESHNESS_LABEL,
  FRESHNESS_TONE,
  freshnessLimits,
  freshnessOf,
  priceFreshnessLine,
} from './freshness';

const NOW = new Date('2026-09-26T12:00:00Z');

describe('freshnessOf', () => {
  it('calls a daily bar from yesterday fresh', () => {
    expect(freshnessOf('2026-09-25T00:00:00Z', '1d', NOW)).toBe('fresh');
  });

  it('keeps Friday bars fresh over a weekend', () => {
    // Friday close seen on Monday noon: 3.5 days.
    expect(freshnessOf('2026-09-25T00:00:00Z', '1d', new Date('2026-09-28T12:00:00Z'))).toBe(
      'fresh',
    );
  });

  it('calls a daily bar a week old stale', () => {
    expect(freshnessOf('2026-09-19T00:00:00Z', '1d', NOW)).toBe('stale');
  });

  it('calls a daily bar a month old old', () => {
    expect(freshnessOf('2026-08-26T00:00:00Z', '1d', NOW)).toBe('old');
  });

  it('gives weekly bars a longer window', () => {
    expect(freshnessOf('2026-09-19T00:00:00Z', '1w', NOW)).toBe('fresh');
    expect(freshnessOf('2026-09-06T00:00:00Z', '1w', NOW)).toBe('stale');
    expect(freshnessOf('2026-08-01T00:00:00Z', '1w', NOW)).toBe('old');
  });

  it('treats intraday like daily (markets close overnight and at weekends)', () => {
    expect(freshnessOf('2026-09-25T20:55:00Z', '5m', NOW)).toBe('fresh');
    expect(freshnessOf('2026-09-01T20:55:00Z', '5m', NOW)).toBe('old');
  });

  it('calls a missing or unreadable timestamp old', () => {
    expect(freshnessOf(null, '1d', NOW)).toBe('old');
    expect(freshnessOf(undefined, '1d', NOW)).toBe('old');
    expect(freshnessOf('not a date', '1d', NOW)).toBe('old');
  });

  it('calls a bar from the future fresh (clock skew)', () => {
    expect(freshnessOf('2026-09-27T00:00:00Z', '1d', NOW)).toBe('fresh');
  });

  it('exposes the limits it uses', () => {
    expect(freshnessLimits('1d')).toEqual({ freshDays: 4, staleDays: 10 });
    expect(freshnessLimits('1w')).toEqual({ freshDays: 10, staleDays: 21 });
  });

  it('maps each state to a pill tone and label', () => {
    expect(FRESHNESS_TONE).toEqual({ fresh: 'positive', stale: 'warn', old: 'negative' });
    expect(FRESHNESS_LABEL.old).toBe('Old');
  });
});

describe('priceFreshnessLine (F63)', () => {
  const now = new Date('2026-12-05T12:00:00Z');
  const row = (ticker: string, last: string, interval = '1d') => ({
    ticker,
    interval,
    last_bar: `${last}T00:00:00Z`,
  });

  it('says every ticker is fresh, to the oldest last price', () => {
    const rows = [row('AAA.US', '2026-12-04'), row('BBB.US', '2026-12-03')];
    expect(priceFreshnessLine(rows, 2, now)).toBe(
      'All 2 tickers have fresh daily prices, to 2026-12-03 at least.',
    );
  });

  it('counts the fresh ones and names the oldest that is behind', () => {
    const rows = [row('AAA.US', '2026-12-04'), row('BBB.US', '2026-11-20')];
    expect(priceFreshnessLine(rows, 2, now)).toBe(
      '1 of 2 tickers has fresh daily prices. 1 is behind, the oldest at 2026-11-20.',
    );
  });

  it('only counts daily prices, and says nothing without them', () => {
    expect(priceFreshnessLine([row('AAA.US', '2026-12-04', '1h')], 1, now)).toBeNull();
  });

  it('says when it read only part of the list', () => {
    const rows = [row('AAA.US', '2026-12-04')];
    expect(priceFreshnessLine(rows, 900, now)).toContain('Of the first 1 ticker');
  });
});

describe('freshness pills (REQ-DATA-SURF-13)', () => {
  it('say a word of their own for every state, so colour never carries it alone', () => {
    const states = ['fresh', 'stale', 'old'] as const;
    expect(states.map((f) => FRESHNESS_LABEL[f])).toEqual(['Fresh', 'Stale', 'Old']);
    expect(new Set(states.map((f) => FRESHNESS_TONE[f])).size).toBe(3);
  });
});
