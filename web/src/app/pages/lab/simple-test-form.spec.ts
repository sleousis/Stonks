import {
  SIMPLE_SUITE,
  defaultsSentence,
  simpleTestErrors,
  simpleTestRequest,
  timeEstimate,
} from './simple-test-form';
import { presetTickers } from './strategy-preset';

const TODAY = new Date(Date.UTC(2026, 8, 28));

describe('simple test form', () => {
  const base = {
    classPath: 'a.b:Momentum',
    tickers: 'spy.us qqq.us',
    universeId: '',
    start: '2025-09-28',
    end: '2026-09-28',
    suite: 'quick' as const,
  };

  it('sends a Quick lab run with default settings on daily bars (ux-ease flow 4)', () => {
    const body = simpleTestRequest(base, TODAY);
    expect(SIMPLE_SUITE).toBe('quick');
    expect(body).toMatchObject({
      strategy: { class_path: 'a.b:Momentum' },
      universe: ['SPY.US', 'QQQ.US'],
      interval: '1d',
      start: '2025-09-28',
      end: '2026-09-28',
      preset: 'quick',
      tuner: 'random',
      budget: 20,
    });
    // Never on trial, never custom tests.
    expect(body.register_if_passes).toBeUndefined();
    expect(body.register_strategy).toBeUndefined();
    expect(body.survival_tests).toBeUndefined();
  });

  it('runs on a saved list and fetches its missing prices first', () => {
    const body = simpleTestRequest({ ...base, tickers: '', universeId: 'us-big' }, TODAY);
    expect(body).toMatchObject({ universe_id: 'us-big', ensure_data: true });
    expect(body.universe).toBeUndefined();
  });

  it('says what is missing in plain words', () => {
    expect(simpleTestErrors({ ...base, classPath: '', tickers: '' })).toEqual({
      strategy: 'Pick a strategy.',
      tickers: 'Enter at least one ticker.',
    });
    expect(simpleTestErrors({ ...base, start: '2026-09-28', end: '2026-01-01' })).toEqual({
      end: 'End must be after start.',
    });
    // A saved list replaces the tickers.
    expect(simpleTestErrors({ ...base, tickers: '', universeId: 'us-big' })).toEqual({});
  });

  it('records the strategy idea as the hypothesis when given', () => {
    expect(simpleTestRequest(base, TODAY, 'Trends persist.').hypothesis).toBe('Trends persist.');
    expect(simpleTestRequest(base, TODAY).hypothesis).toBeUndefined();
  });

  it('runs the suite the person used last', () => {
    expect(simpleTestRequest({ ...base, suite: 'promotion' }, TODAY).preset).toBe('promotion');
  });

  it('states the defaults in one sentence', () => {
    expect(defaultsSentence('quick', { months: 12 })).toBe(
      'Quick tests on the last 12 months, daily.',
    );
    expect(defaultsSentence('promotion', { start: '2024-01-02', end: '2025-01-02' })).toBe(
      'Full tests on 2024-01-02 to 2025-01-02, daily.',
    );
  });

  it('gives a time estimate only where it holds', () => {
    expect(timeEstimate('quick')).toBe('usually under a minute');
    expect(timeEstimate('promotion')).toBe('usually a few minutes');
    expect(timeEstimate('standard')).toBeNull();
    expect(timeEstimate(undefined)).toBeNull();
  });

  it("reads a saved strategy's own tickers (NB-09)", () => {
    expect(presetTickers({ ticker: 'spy.us', allocation: 1 })).toBe('SPY.US');
    expect(presetTickers({ tickers: ['AAPL.US', 'msft.us'] })).toBe('AAPL.US, MSFT.US');
    expect(presetTickers({ lookback_days: 20 })).toBe('');
  });
});
