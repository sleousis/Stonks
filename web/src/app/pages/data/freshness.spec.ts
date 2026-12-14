import { FRESHNESS_LABEL, FRESHNESS_TONE, behindText, priceFreshnessLine } from './freshness';

describe('priceFreshnessLine (F63)', () => {
  const counts = {
    tickers: 5,
    fresh: 5,
    behind: 0,
    fresh_to: '2026-12-03',
    oldest: null,
    stored: 5,
  };

  it('says every ticker is fresh, to the oldest last price', () => {
    expect(priceFreshnessLine(counts)).toBe(
      'All 5 tickers have fresh daily prices, to 2026-12-03 at least.',
    );
    expect(priceFreshnessLine({ ...counts, tickers: 1, fresh: 1 })).toBe(
      'The ticker has fresh daily prices, to 2026-12-03 at least.',
    );
  });

  it('counts the fresh ones and names the oldest that is behind', () => {
    expect(
      priceFreshnessLine({ ...counts, tickers: 2, fresh: 1, behind: 1, oldest: '2026-11-20' }),
    ).toBe('1 of 2 tickers has fresh daily prices. 1 is behind, the oldest at 2026-11-20.');
    expect(priceFreshnessLine({ ...counts, fresh: 3, behind: 2, oldest: '2026-11-20' })).toBe(
      '3 of 5 tickers have fresh daily prices. 2 are behind, the oldest at 2026-11-20.',
    );
  });

  it('says nothing when no ticker that still trades has prices', () => {
    expect(priceFreshnessLine({ ...counts, tickers: 0, fresh: 0, stored: 3 })).toBeNull();
  });
});

describe('behindText (REQ-DATA-FRESH-4)', () => {
  const last_bar = new Date(Date.now() - 12 * 86_400_000).toISOString();

  it("counts the trading days of the ticker's own exchange, as the server sends them", () => {
    expect(behindText({ freshness: 'stale', missed_sessions: 1, last_bar })).toBe(
      '1 trading day behind',
    );
    expect(behindText({ freshness: 'old', missed_sessions: 8, last_bar })).toBe(
      '8 trading days behind',
    );
    expect(behindText({ freshness: 'fresh', missed_sessions: 0, last_bar })).toBe('');
  });

  it('gives the age of the last price when it is long ago or no calendar knows the exchange', () => {
    expect(behindText({ freshness: 'old', missed_sessions: null, last_bar })).toBe(
      'Last price 12d ago',
    );
    expect(behindText({ freshness: 'old', missed_sessions: 82, last_bar })).toBe(
      'Last price 12d ago',
    );
  });
});

describe('freshness pills (REQ-DATA-SURF-13)', () => {
  it('say a word of their own for every state, so colour never carries it alone', () => {
    const states = ['fresh', 'stale', 'old'] as const;
    expect(states.map((f) => FRESHNESS_LABEL[f])).toEqual(['Fresh', 'Stale', 'Old']);
    expect(states.map((f) => FRESHNESS_TONE[f])).toEqual(['positive', 'warn', 'negative']);
  });
});
