import { durationWords, longRunHint, runMinutes } from './long-run';

describe('long lab runs (REQ-LAB-UI-8)', () => {
  it('says nothing for an everyday run', () => {
    expect(longRunHint({ suite: 'quick', budget: 20, tickers: 5 })).toBeNull();
    expect(longRunHint({ suite: 'standard', budget: 100, tickers: 50 })).toBeNull();
    expect(longRunHint({ suite: 'custom', budget: null, tickers: null })).toBeNull();
  });

  it('names each reason a run is long and gives a rough length', () => {
    expect(longRunHint({ suite: 'promotion', budget: 20, tickers: 5 })).toEqual({
      reasons: ['the Full tests'],
      estimate: 'about 4 minutes',
    });
    expect(longRunHint({ suite: 'quick', budget: 200, tickers: 5 })).toEqual({
      reasons: ['more than 100 settings to try'],
      estimate: 'about 5 minutes',
    });
    const big = longRunHint({ suite: 'promotion', budget: 200, tickers: 120 })!;
    expect(big.reasons).toEqual([
      'the Full tests',
      'more than 100 settings to try',
      'more than 50 tickers',
    ]);
    expect(big.estimate).toBe('about 8 hours');
  });

  it('scales with settings and tickers, never below the suite', () => {
    expect(runMinutes({ suite: 'quick', budget: 20, tickers: 1 })).toBe(0.5);
    expect(runMinutes({ suite: 'quick', budget: 40, tickers: 20 })).toBe(2);
    expect(runMinutes({ suite: 'standard', budget: null, tickers: null })).toBe(1.5);
  });

  it('says a length in plain words', () => {
    expect(durationWords(0.4)).toBe('under a minute');
    expect(durationWords(1.2)).toBe('about a minute');
    expect(durationWords(7.6)).toBe('about 8 minutes');
    expect(durationWords(43)).toBe('about 45 minutes');
    expect(durationWords(70)).toBe('about an hour');
    expect(durationWords(200)).toBe('about 3 hours');
  });
});
