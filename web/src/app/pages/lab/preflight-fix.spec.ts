import { preflightFix } from './preflight-fix';

describe('preflightFix (REQ-LAB-UI-10)', () => {
  it('offers to fetch data when bars are missing', () => {
    expect(
      preflightFix(
        'lab preflight failed:\n- [no_data] no 1d bars for any of SPY.US between 2025-01-01 and 2026-01-01: ingest prices first (stonks ingest prices)',
      ),
    ).toBe('fetch');
    expect(
      preflightFix('lab preflight failed:\n- [missing_data] 2 of 3 tickers have no 1d bars'),
    ).toBe('fetch');
    expect(
      preflightFix(
        'the lake has no priced 1d bars for these tickers between 2025-01-01 and 2026-01-01: ingest prices for the window first, or turn on ensure_data to fetch them',
      ),
    ).toBe('fetch');
  });

  it('sends an unknown universe to Universes, even with missing bars beside it', () => {
    expect(
      preflightFix(
        "lab preflight failed:\n- [no_data] no 1d bars\n- [unknown_universe] unknown universe 'gone': it has no universe_membership rows",
      ),
    ).toBe('universes');
    expect(preflightFix("no universe 'gone'")).toBe('universes');
  });

  it('names no fix for any other failure', () => {
    expect(preflightFix(null)).toBeNull();
    expect(preflightFix('')).toBeNull();
    expect(preflightFix('The test stopped because of a problem on our side.')).toBeNull();
    expect(preflightFix('lab preflight failed:\n- [no_benchmark] no SPY.US bars')).toBeNull();
  });
});
