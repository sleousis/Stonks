import type { LabRunRequest } from '../../api/models';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { humanize } from '../ui/param-form/param-spec';

export type SurvivalTestName = NonNullable<LabRunRequest['survival_tests']>[number];

export interface SurvivalTestInfo {
  id: SurvivalTestName;
  /** A plain name ("Higher costs"). */
  label: string;
  /** One line: what the test guards against, then how. */
  hint: string;
  /** Slow tests say so in the picker. */
  slow?: boolean;
  /** Reported for information only: it never fails a run. */
  informational?: boolean;
}

/**
 * Every robustness test the engine runs (28, plus a legacy alias), in the
 * order a suite runs them. The server's `stonks.lab.survival.registry`
 * discovers them; `production/golive.py` names them the same way.
 */
export const SURVIVAL_TESTS: readonly SurvivalTestInfo[] = [
  {
    id: 'oos',
    label: msg('Out of sample'),
    hint: msg(
      'Guards against settings that only fit the past: scores the winner on data the search never saw.',
    ),
  },
  {
    id: 'period_stability',
    label: msg('Period stability'),
    hint: msg(
      'Guards against one lucky stretch carrying the result: checks each sub-period on its own.',
    ),
  },
  {
    id: 'perturbation',
    label: msg('Noisy prices'),
    hint: msg(
      'Guards against a fragile edge: adds small noise to the prices and checks the results hold.',
    ),
  },
  {
    id: 'walk_forward',
    label: msg('Rolling retest'),
    hint: msg(
      'Guards against settings that go stale: tunes on the past, tests on the next slice, and repeats.',
    ),
    slow: true,
  },
  {
    id: 'deflated_sharpe',
    label: msg('Luck from many tries'),
    hint: msg(
      'Guards against a good score found by trying many settings: discounts the score for every try.',
    ),
  },
  {
    id: 'pbo',
    label: msg('Picked the luckiest setting'),
    hint: msg(
      'Guards against picking the luckiest setting: measures how often the best one loses on new data.',
    ),
  },
  {
    id: 'data_snooping',
    label: msg('Beats cash after many tries'),
    hint: msg(
      'Guards against a winner found by trying many settings: the best one must still beat cash once every try is counted.',
    ),
  },
  {
    id: 'mc_trades',
    label: msg('Reshuffled trades'),
    hint: msg(
      'Guards against a lucky order of trades: reshuffles them to see how deep the drops could get.',
    ),
  },
  {
    id: 'cost_stress',
    label: msg('Higher costs'),
    hint: msg(
      'Guards against an edge that costs eat: runs again at two and three times the trading costs.',
    ),
  },
  {
    id: 'plateau',
    label: msg('Nearby settings'),
    hint: msg(
      'Guards against one magic value: checks that settings close to the winner also work.',
    ),
  },
  {
    id: 'cross_instrument',
    label: msg('Other tickers'),
    hint: msg(
      'Guards against an edge that lives in one name: runs on each ticker and on held-out ones.',
    ),
  },
  {
    id: 'benchmark_relative',
    label: msg('Beats the benchmark'),
    hint: msg(
      'Guards against paying for plain market moves: it must beat simply holding the benchmark.',
    ),
  },
  {
    id: 'mcpt',
    label: msg('Shuffled prices'),
    hint: msg(
      'Guards against patterns found in noise: it must beat the same strategy on shuffled prices.',
    ),
    slow: true,
  },
  {
    id: 'event_study',
    label: msg('After each signal'),
    hint: msg(
      'Guards against signals that do nothing: prices must move after its entries beyond their usual drift.',
    ),
  },
  {
    id: 'vs_random',
    label: msg('Beats random data'),
    hint: msg(
      'Guards against a search that finds a winner anywhere: the same search on random look-alike prices must find clearly less.',
    ),
    slow: true,
  },
  {
    id: 'cpcv',
    label: msg('Many data splits'),
    hint: msg(
      'Guards against one lucky split of the data: tests on many train and test splits it never saw.',
    ),
    slow: true,
  },
  {
    id: 'crisis',
    label: msg('Past crises'),
    hint: msg(
      "Guards against a strategy that breaks in a crash: its drops in past crises must stay near the benchmark's.",
    ),
  },
  {
    id: 'signal_ic',
    label: msg('Signal ranking'),
    hint: msg(
      'Shows how well its scores ranked the moves that followed. For information: it never fails a run.',
    ),
    informational: true,
  },
  {
    id: 'drift',
    label: msg('Drift in the data'),
    hint: msg(
      'Guards against test data unlike the training data: compares how the inputs are spread in each.',
    ),
  },
  {
    id: 'runs_test',
    label: msg('Win and loss streaks'),
    hint: msg('Guards against results that come in clumps: checks wins and losses are spread out.'),
  },
  {
    id: 'stress',
    label: msg('Rough conditions'),
    hint: msg(
      'Guards against a strategy that only works in good times: simulates many test periods and checks the bad ones.',
    ),
    slow: true,
  },
  {
    id: 'pool_correlation',
    label: msg('Adds something new'),
    hint: msg(
      'Guards against copying what already runs: its returns must not move with the approved strategies.',
    ),
  },
  {
    id: 'walk_forward_mcpt',
    label: msg('Rolling retest on shuffled prices'),
    hint: msg(
      'Guards against a rolling retest result that noise could match: repeats it on shuffled prices.',
    ),
    slow: true,
  },
  {
    id: 'forecast_skill',
    label: msg('Beats simple forecasts'),
    hint: msg(
      'Guards against a forecasting model with no skill: it must beat simple forecasts, such as tomorrow equals today.',
    ),
  },
  {
    id: 'model_vs_equal_weight',
    label: msg('Beats the plain average of its factors'),
    hint: msg(
      'Guards against a trained model that adds nothing: it must beat giving each of its factors the same weight, on the same dates and costs.',
    ),
  },
  {
    id: 'rank_gap',
    label: msg('With and without the sell rank'),
    hint: msg(
      'Shows what keeping a held name until it falls below a lower sell rank does to trading, costs and return. For information: it never fails a run.',
    ),
    informational: true,
  },
  {
    id: 'capacity',
    label: msg('Room to grow'),
    hint: msg(
      'Shows the amount of money at which its trading costs would double. For information: it never fails a run.',
    ),
    informational: true,
  },
  {
    id: 'lookahead',
    label: msg('No peeking ahead'),
    hint: msg(
      'Guards against a strategy that sees the future or answers at random: hides the data after a few of its decisions, asks again and checks its signals stay the same.',
    ),
  },
  // Legacy alias of `mcpt`, still in stored reports.
  {
    id: 'permutation',
    label: msg('Shuffled prices'),
    hint: msg(
      'Guards against patterns found in noise: it must beat the same strategy on shuffled prices.',
    ),
    slow: true,
  },
];

/** How many robustness tests the engine has (the legacy alias not counted). */
export const SURVIVAL_TEST_COUNT = SURVIVAL_TESTS.filter((t) => t.id !== 'permutation').length;

/** A test's info, or `null` for an id the console does not know. */
export function testInfo(id: string): SurvivalTestInfo | null {
  return SURVIVAL_TESTS.find((t) => t.id === id) ?? null;
}

/** A robustness test's display name ("Out of sample"); unknown ids are humanized. */
export function testLabel(id: string): string {
  const label = testInfo(id)?.label;
  return label ? t(label) : humanize(id);
}

/** What a robustness test guards against, in one line ('' when unknown). */
export function testHint(id: string): string {
  const hint = testInfo(id)?.hint;
  return hint ? t(hint) : '';
}

const pct = (v: string) => `${(Number(v) * 100).toFixed(1)}%`;

/** Machine notes the engine writes, and how each reads in plain words. */
const NOTE_WORDS: readonly [RegExp, (m: RegExpExecArray) => string][] = [
  [
    /insufficient trades: (\d+) < (\d+)/,
    (m) =>
      m[1] === '1'
        ? t('Only 1 trade on the unseen data, it needs {need}.', { need: m[2] })
        : t('Only {n} trades on the unseen data, it needs {need}.', { n: m[1], need: m[2] }),
  ],
  [
    /insufficient data: (\d+) validation returns < (\d+)/,
    (m) =>
      m[1] === '1'
        ? t('Only 1 day of unseen data, it needs {need}. Try a longer window.', { need: m[2] })
        : t('Only {n} days of unseen data, it needs {need}. Try a longer window.', {
            n: m[1],
            need: m[2],
          }),
  ],
  [/no trades in the validation window/, () => t('It made no trades on the unseen data.')],
  [/insufficient data/, () => t('There was not enough data for this test. Try a longer window.')],
  [/Sharpe of exactly 0|no trading/, () => t('It never traded in any period.')],
  [
    /max drawdown (-?[\d.]+) below (-?[\d.]+)/,
    (m) =>
      t('Its worst drop on the unseen data was {drop}, the limit is {limit}.', {
        drop: pct(m[1]),
        limit: pct(m[2]),
      }),
  ],
  [/^(Sharpe|PSR\(0\)) /, () => t('Its return for the risk taken was too low on the unseen data.')],
  [/^DSR /, () => t('After counting every setting tried, the result could still be luck.')],
  [/break-even multiple/, () => t('Higher trading costs would wipe out its gains.')],
  [/speed limit/, () => t('It trades so often that costs eat too much of its return.')],
  [/borrow fees/, () => t('Higher borrowing fees would wipe out its gains.')],
  [
    /^With the separate sell rank .* traded (\S+) times .* paid (\S+%) .* returned (\S+%)\. Without it: (\S+) times, (\S+%) and (\S+%)/,
    (m) =>
      t(
        'With the sell rank it traded {turnover} times its size a year, paid {cost} in costs and returned {ret}. Without it: {turnover0} times, {cost0} and {ret0}.',
        { turnover: m[1], cost: m[2], ret: m[3], turnover0: m[4], cost0: m[5], ret0: m[6] },
      ),
  ],
  [/no separate sell rank/, () => t('It has no separate sell rank to compare.')],
  [
    /^Costs double from (\S+%) to (\S+%) a year at about ([\d,]+)/,
    (m) =>
      t('Its costs double, from {cost} to {twice} a year, at about {money}.', {
        cost: m[1],
        twice: m[2],
        money: formatNumber(Number(m[3].replace(/,/g, '')), { digits: 0 }),
      }),
  ],
  [
    /^Costs do not double up to ([\d,]+)/,
    (m) =>
      t('Its costs do not double up to {money}, the most this test tries.', {
        money: formatNumber(Number(m[1].replace(/,/g, '')), { digits: 0 }),
      }),
  ],
  [/charges no costs|paid no costs/, () => t('It paid no trading costs, so there is no amount.')],
  [/positive_share/, () => t('Too few of the retests made money.')],
  [/oos_score_mean/, () => t('On average the retests lost money.')],
  [/^wfe /, () => t('It kept too little of its past return in the retests.')],
  [/^No look-ahead:/, () => t('Its signals stayed the same with the later data hidden.')],
  [
    /^Look-ahead found:/,
    () =>
      t(
        'Its signals changed when the later data was hidden, so it used something it could not have known on the day.',
      ),
  ],
  [
    /^Random results:/,
    () =>
      t(
        'It gave different signals for the same day and the same data, so its result is partly chance. Give it a fixed seed, then test it again.',
      ),
  ],
  [
    /^No signals on the /,
    () => t('It gave no signal on the days we checked, so we could not tell. Try a longer window.'),
  ],
  [
    /^warm-up: \d+ of \d+ signals changed/,
    () =>
      t(
        'Some of its signals change with less history, so its result also depends on where the data starts.',
      ),
  ],
  [
    /^not run:/,
    () =>
      t(
        'The computer ran short of memory, so this test has no answer. Run the lab again when less is running.',
      ),
  ],
  [/^matrix/, () => t('It did not hold up across different retest lengths.')],
];

/** The tests that judged a run: one that was not needed neither passes nor fails. */
export function neededReports<T extends { not_needed?: boolean }>(reports: readonly T[]): T[] {
  return reports.filter((r) => !r.not_needed);
}

/** A test that could not run ends its notes with this (`NOT_RUN_NOTE` in core/protocols.py). */
const NOT_RUN = /(^|;\s*)not run:/;

/** The pill of a test: one that could not run has no answer, so it did not fail either. */
export function testStatus(report: {
  passed: boolean;
  notes?: string | null;
  not_needed?: boolean;
}): 'not_needed' | 'no_answer' | 'pass' | 'fail' {
  if (report.not_needed) return 'not_needed';
  if (report.passed) return 'pass';
  return NOT_RUN.test(report.notes ?? '') ? 'no_answer' : 'fail';
}

/** Why a test passed, when its notes say nothing plain. */
const PASS_WORDS: Readonly<Record<string, string>> = {
  oos: msg('It did well on data the search never saw.'),
  period_stability: msg('It did about as well in each part of the window.'),
  perturbation: msg('Small noise in the prices barely changed its results.'),
  walk_forward: msg('It kept working when retested on each next slice of time.'),
  deflated_sharpe: msg('The result still stands after counting every setting tried.'),
  cost_stress: msg('Its gains survive double and triple trading costs.'),
  signal_ic: msg('For information only. It never fails a run.'),
  rank_gap: msg('For information only. It never fails a run.'),
  capacity: msg('For information only. It never fails a run.'),
  model_vs_equal_weight: msg(
    'The trained model beat the plain average of its factors, on the same dates and costs.',
  ),
};

/** Why a test failed, when its notes say nothing plain. */
const FAIL_WORDS: Readonly<Record<string, string>> = {
  oos: msg('It did not do well enough on data the search never saw.'),
  period_stability: msg('Its results swung too much from one part of the window to the next.'),
  perturbation: msg('Small noise in the prices changed its results too much.'),
  walk_forward: msg('It stopped working when retested on later slices of time.'),
  deflated_sharpe: msg('After counting every setting tried, the result could still be luck.'),
  cost_stress: msg('Higher trading costs would wipe out its gains.'),
  model_vs_equal_weight: msg(
    'The trained model did not beat the plain average of its factors, on the same dates and costs. The plain average is the better choice.',
  ),
};

/**
 * One plain sentence on why a robustness test passed or failed, from its
 * notes when the engine wrote a known reason, else from the test's id.
 * Raw notes ("window=val", "insufficient trades: 5 < 20") never show.
 */
export function testReason(report: {
  test_id: string;
  passed: boolean;
  notes: string;
  not_needed?: boolean;
}): string {
  if (report.not_needed)
    return t('Not needed: the strategy has one setting, so nothing was picked from many.');
  const tickers = /universe has (\d+) tickers?; .*needs at least (\d+)/.exec(report.notes ?? '');
  if (tickers)
    return t('It needs at least {need} tickers, this run had {n}.', {
      need: tickers[2],
      n: tickers[1],
    });
  const sentences: string[] = [];
  for (const part of (report.notes ?? '').split(/;\s*/)) {
    const note = part.replace(/^failed:\s*/, '').trim();
    const known = NOTE_WORDS.find(([pattern]) => pattern.test(note));
    if (!known) continue;
    const sentence = known[1](known[0].exec(note)!);
    if (!sentences.includes(sentence)) sentences.push(sentence);
  }
  if (sentences.length) return sentences.join(' ');
  if (report.passed) return t(PASS_WORDS[report.test_id] ?? msg('It passed this test.'));
  return t(FAIL_WORDS[report.test_id] ?? msg('It did not pass this test.'));
}
