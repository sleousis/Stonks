import {
  buildSignalIcRequest,
  buildSweepRequest,
  defaultSignalIcForm,
  defaultSweepForm,
  parseHorizons,
  signalIcErrors,
  sweepErrors,
} from './research-requests';

const TODAY = new Date(Date.UTC(2026, 8, 26));
const WHY = { hypothesis: '  Trends persist for weeks here ', premortem: 'Chop' };

describe('sweep requests', () => {
  it('sends tickers, the suite and the search, and every strategy by default', () => {
    const f = { ...defaultSweepForm(TODAY), tickers: 'spy.us qqq.us', ...WHY };
    expect(sweepErrors(f)).toEqual({});
    expect(buildSweepRequest(f)).toEqual({
      // REQ-LAB-DATA-12: the window ends before the 12-month lockbox
      start: '2023-09-25',
      end: '2025-09-25',
      interval: '1d',
      universe: ['SPY.US', 'QQQ.US'],
      preset: 'quick',
      tuner: 'random',
      budget: 20,
      objective: 'sharpe',
      hypothesis: 'Trends persist for weeks here',
      premortem: 'Chop',
    });
  });

  it('sends a universe id and picked strategies instead', () => {
    const f = {
      ...defaultSweepForm(TODAY),
      basket: 'universe' as const,
      universeId: 'sp500',
      strategies: ['pkg.mod:Momentum'],
    };
    const body = buildSweepRequest(f);
    expect(body.universe_id).toBe('sp500');
    expect(body.universe).toBeUndefined();
    expect(body.strategies).toEqual(['pkg.mod:Momentum']);
  });

  it('says what is missing', () => {
    const empty = sweepErrors(defaultSweepForm(TODAY));
    expect(empty['tickers']).toBe('Enter at least one ticker.');
    // REQ-LAB-RUN-12: every sweep says what it looks for and how it could fail
    expect(empty['hypothesis']).toBeTruthy();
    expect(empty['premortem']).toBe('Say how the strategies could fail.');
    expect(sweepErrors({ ...defaultSweepForm(TODAY), ...WHY, hypothesis: 'short' })).toEqual(
      expect.objectContaining({ hypothesis: expect.stringContaining('20 characters') }),
    );
    expect(
      sweepErrors({ ...defaultSweepForm(TODAY), ...WHY, basket: 'universe', budget: 0 }),
    ).toEqual({
      universe: 'Pick a universe.',
      budget: 'Between 1 and 1000.',
    });
  });
});

const TEN = 'a.us b.us c.us d.us e.us f.us g.us h.us i.us j.us';

describe('signal check requests', () => {
  it('sends the strategy, tickers and window, horizons only when typed', () => {
    const f = { ...defaultSignalIcForm(TODAY), classPath: 'pkg.mod:Momentum', tickers: TEN };
    expect(signalIcErrors(f)).toEqual({});
    expect(buildSignalIcRequest(f)).toEqual({
      strategy: { class_path: 'pkg.mod:Momentum' },
      universe: ['A.US', 'B.US', 'C.US', 'D.US', 'E.US', 'F.US', 'G.US', 'H.US', 'I.US', 'J.US'],
      start: '2025-09-26',
      end: '2026-09-26',
      interval: '1d',
    });
    expect(buildSignalIcRequest({ ...f, horizons: '21, 1 5' }).horizons).toEqual([1, 5, 21]);
  });

  it('needs at least 10 tickers before it runs', () => {
    const f = { ...defaultSignalIcForm(TODAY), classPath: 'x:Y', tickers: 'a.us b.us' };
    expect(signalIcErrors(f)['tickers']).toBe('Needs at least 10 tickers.');
  });

  it('checks horizons', () => {
    expect(parseHorizons('1, 600')).toBeNull();
    const f = { ...defaultSignalIcForm(TODAY), classPath: 'x:Y', tickers: 'A', horizons: '1.5' };
    expect(signalIcErrors(f)['horizons']).toContain('Whole numbers of bars');
  });
});
