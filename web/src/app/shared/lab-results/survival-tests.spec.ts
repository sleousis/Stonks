import { testLabel, testReason, testStatus } from './survival-tests';
import { BACKTEST_RESULT_FULL } from '../../../testing/lab-fixtures';
import { benchmarkHeadline, verdictSentence } from './lab-run-result';
import { signalIcEmptyText } from './signal-ic-result';
import { PILL_WORDS } from '../ui/status-pill';

describe('testReason', () => {
  const r = (test_id: string, passed: boolean, notes: string) => ({ test_id, passed, notes });

  it('turns machine notes into one plain sentence', () => {
    expect(testReason(r('oos', false, 'insufficient trades: 1 < 20'))).toBe(
      'Only 1 trade on the unseen data, it needs 20.',
    );
    expect(testReason(r('oos', false, 'insufficient trades: 5 < 20'))).toBe(
      'Only 5 trades on the unseen data, it needs 20.',
    );
    expect(testReason(r('oos', false, 'max drawdown -0.420 below -0.3'))).toBe(
      'Its worst drop on the unseen data was -42.0%, the limit is -30.0%.',
    );
    expect(
      testReason(
        r('walk_forward', false, 'metric=sharpe; rolling; embargo=0d; failed: wfe 0.10 < 0.5'),
      ),
    ).toBe('It kept too little of its past return in the retests.');
  });

  it('says why the look-ahead check passed or failed (REQ-LAB-SURV-18)', () => {
    const clean =
      'No look-ahead: all 24 signals on 3 days stayed the same with the data after each decision removed';
    expect(
      testReason(r('lookahead', true, `${clean}; warm-up: 250 bars of history are enough.`)),
    ).toBe('Its signals stayed the same with the later data hidden.');
    const warm = testReason(
      r(
        'lookahead',
        true,
        `${clean}; warm-up: 4 of 24 signals changed with only 250 bars of history, so results depend on where the data starts.`,
      ),
    );
    expect(warm).toContain('Its signals stayed the same with the later data hidden.');
    expect(warm).toContain('Some of its signals change with less history');
    expect(
      testReason(
        r('lookahead', false, 'Look-ahead found: 9 of 24 signals changed when the data after'),
      ),
    ).toContain('could not have known on the day');
    expect(
      testReason(r('lookahead', false, 'Random results: 9 of 24 signals changed when the same')),
    ).toContain('Give it a fixed seed');
    expect(
      testReason(r('lookahead', false, 'No signals on the 3 days checked, so look-ahead')),
    ).toBe('It gave no signal on the days we checked, so we could not tell. Try a longer window.');
  });

  it('never shows raw notes', () => {
    expect(testReason(r('period_stability', true, 'window=val'))).toBe(
      'It did about as well in each part of the window.',
    );
    expect(testReason(r('perturbation', false, 'seed=0; window=val'))).not.toContain('=');
    expect(testReason(r('odd_test', true, 'k=v'))).toBe('It passed this test.');
  });

  it('says how many tickers the signal check needs', () => {
    expect(
      testReason(
        r(
          'signal_ic',
          true,
          'n/a: universe has 8 tickers; IC analysis needs at least 10; window x',
        ),
      ),
    ).toBe('It needs at least 10 tickers, this run had 8.');
  });
});

describe('a test that could not run', () => {
  const report = {
    test_id: 'walk_forward',
    passed: false,
    notes: 'not run: the computer ran short of memory, so there is no answer',
  };

  it('has no answer instead of a failure, and says why', () => {
    expect(testStatus(report)).toBe('no_answer');
    expect(testReason(report)).toContain('ran short of memory');
    expect(PILL_WORDS['no_answer']).toBe('No answer');
  });

  it('is not counted as a failure in the sentence of the run', () => {
    const say = (...reports: object[]) =>
      verdictSentence({
        verdict: 'fail',
        robustness: 'did_not_survive',
        survival_reports: reports,
      } as unknown as Parameters<typeof verdictSentence>[0]);
    const oos = { test_id: 'oos', passed: false, notes: 'sharpe 0.1 < 0.5' };
    expect(say(report)).not.toContain('failed');
    expect(say(report)).toContain('have no answer');
    expect(say(report, oos)).toContain('It failed 1 of 2');
  });

  it('changes nothing for the other results', () => {
    expect(testStatus({ passed: false, notes: 'error: the test did not finish' })).toBe('fail');
    expect(testStatus({ passed: false, notes: 'insufficient trades: 5 < 20' })).toBe('fail');
    expect(testStatus({ passed: true, notes: '' })).toBe('pass');
    expect(testStatus({ passed: true, notes: '', not_needed: true })).toBe('not_needed');
  });
});

describe('the figures of a ranking strategy', () => {
  const say = (test_id: string, notes: string) => testReason({ test_id, passed: true, notes });

  it('compares the run with and without the separate sell rank', () => {
    expect(
      say(
        'rank_gap',
        'With the separate sell rank the book traded 3.1 times its size a year, paid 0.40% in costs and returned +8.20%. Without it: 6.0 times, 0.90% and +7.10%.',
      ),
    ).toBe(
      'With the sell rank it traded 3.1 times its size a year, paid 0.40% in costs and returned +8.20%. Without it: 6.0 times, 0.90% and +7.10%.',
    );
    expect(say('rank_gap', 'n/a: the strategy has no separate sell rank')).toBe(
      'It has no separate sell rank to compare.',
    );
  });

  it('says how much money its costs allow', () => {
    expect(say('capacity', 'Costs double from 0.52% to 1.04% a year at about 48,000,000.')).toBe(
      'Its costs double, from 0.52% to 1.04% a year, at about 48,000,000.',
    );
    expect(say('capacity', 'n/a: the strategy paid no costs')).toBe(
      'It paid no trading costs, so there is no amount.',
    );
  });
});

describe('model against the plain average', () => {
  const r = (passed: boolean) => ({
    test_id: 'model_vs_equal_weight',
    passed,
    notes: 'The model did not beat the simple average of its factors: +1.00% a year',
  });

  it('says in words when a trained model does not beat the plain average', () => {
    expect(testReason(r(false))).toBe(
      'The trained model did not beat the plain average of its factors, on the same dates and costs. The plain average is the better choice.',
    );
    expect(testReason(r(true))).toBe(
      'The trained model beat the plain average of its factors, on the same dates and costs.',
    );
    expect(testLabel('model_vs_equal_weight')).toBe('Beats the plain average of its factors');
  });
});

describe('testLabel', () => {
  it('uses plain names, no acronyms', () => {
    expect(testLabel('deflated_sharpe')).toBe('Luck from many tries');
    expect(testLabel('pbo')).toBe('Picked the luckiest setting');
    expect(testLabel('mcpt')).toBe('Shuffled prices');
    expect(testLabel('cpcv')).toBe('Many data splits');
    expect(testLabel('walk_forward')).toBe('Rolling retest');
  });
});

describe('benchmarkHeadline', () => {
  it('puts the held-out return and worst drop next to the benchmark', () => {
    const figures = benchmarkHeadline({
      benchmark: {
        ...BACKTEST_RESULT_FULL.benchmark!,
        benchmark_cagr: 0.1,
        benchmark_max_dd: -0.12,
      },
      survival_reports: [
        {
          test_id: 'oos',
          passed: true,
          metrics: { cagr_oos: 0.25, max_drawdown_oos: -0.171 },
          notes: '',
        },
      ],
    });
    expect(figures.map((f) => [f.label, f.value])).toEqual([
      ['Yearly return vs benchmark', '25.00% vs 10.00%'],
      ['Worst drop vs benchmark', '-17.10% vs -12.00%'],
    ]);
  });
});

describe('signalIcEmptyText', () => {
  it('says plainly how many tickers the check needs', () => {
    expect(
      signalIcEmptyText({
        n_tickers: 8,
        note: 'universe has 8 tickers; IC analysis needs at least 10',
      }),
    ).toBe('Not enough tickers to rank. The check needs at least 10, this one had 8.');
    expect(signalIcEmptyText({ n_tickers: 12 })).toContain('Not enough data');
  });
});
