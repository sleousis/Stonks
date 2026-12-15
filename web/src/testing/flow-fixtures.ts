// The summary of a rule strategy's result for tests.
import type { EquityPoint, FlowResultView, FlowVerdict } from '../app/api/models';

const curve = (...values: number[]): EquityPoint[] =>
  values.map((value, i) => ({ timestamp: `2025-0${i + 1}-02T00:00:00`, value }));

const say = (code: FlowVerdict['code'], params: FlowVerdict['params'] = {}): FlowVerdict => ({
  code,
  params,
  message: 'in English',
});

/** Judged: worse than holding the same stocks. */
export function flowSummary(overrides: Partial<FlowResultView> = {}): FlowResultView {
  return {
    verdict: say('worse_than_names'),
    next: { code: 'change_one', message: 'in English', reason: 'in English' },
    judged: true,
    made: 0.1,
    worst_drop: -0.12,
    yearly: 0.08,
    sharpe: 0.7,
    sortino: 0.9,
    calmar: 0.6,
    n_trades: 41,
    n_open: 2,
    equity: curve(10_000, 9_500, 11_000),
    comparisons: [
      {
        kind: 'names',
        name: 'EW',
        made: 0.3,
        worst_drop: -0.2,
        yearly: 0.22,
        sharpe: 1.1,
        sortino: 1.4,
        calmar: 1.1,
        equity: curve(10_000, 11_000, 13_000),
      },
      {
        kind: 'market',
        name: 'SPY.US',
        made: 0.25,
        worst_drop: -0.15,
        yearly: 0.18,
        sharpe: 1.3,
        sortino: 1.7,
        calmar: 1.2,
        equity: curve(10_000, 10_500, 12_500),
      },
    ],
    trades: Array.from({ length: 7 }, (_, i) => ({
      ticker: `T${i}.US`,
      bought: `2025-03-0${i + 1}T00:00:00`,
      sold: i ? `2025-03-1${i}T00:00:00` : null,
      return_pct: i % 2 ? 0.05 : -0.02,
    })),
    n_checks: 3,
    tunable_numbers: 6,
    data_until: '2025-12-31',
    luck: { sharpe: 0.7, luck_sharpe: 0.85, tries: 20 },
    ...overrides,
  };
}

/** 12 trades in 5 months: nothing yearly is known. */
export function tooFewSummary(): FlowResultView {
  const full = flowSummary();
  const none = { yearly: null, sharpe: null, sortino: null, calmar: null };
  return {
    ...full,
    ...none,
    verdict: say('too_few', { n: 12, months: 5, min_trades: 30 }),
    next: { code: 'longer', message: 'in English', reason: 'in English' },
    judged: false,
    n_trades: 12,
    comparisons: full.comparisons.map((c) => ({ ...c, ...none })),
    luck: null,
  };
}
