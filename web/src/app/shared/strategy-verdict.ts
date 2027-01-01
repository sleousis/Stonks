import type { GoLiveCheckView, GoLiveReport, StrategyStatus } from '../api/models';
import { formatNumber, formatPercent } from '../core/format/format';
import { msg, t } from '../core/i18n/translate';
import { goliveDetail } from './golive-detail';

/**
 * One plain verdict per strategy (F33): is it worth following? Built from
 * the go-live check, its trial result and its robustness tests, in words a
 * person who is not a quant can act on. The figures stay under "Details".
 */
export type VerdictLevel = 'worth' | 'promising' | 'on_trial' | 'not_yet';

export const VERDICT_WORDS: Readonly<Record<VerdictLevel, string>> = {
  worth: msg('Worth following'),
  promising: msg('Promising, needs more data'),
  on_trial: msg('On trial'),
  not_yet: msg('Not good enough yet'),
};

export type VerdictTone = 'positive' | 'warn' | 'info' | 'negative';

/**
 * The status pill tone for each verdict (text and a mark too, never colour
 * alone). Being On trial is the normal state of a young strategy, so it is
 * information, never a warning or danger (R03).
 */
export const VERDICT_TONES: Readonly<Record<VerdictLevel, VerdictTone>> = {
  worth: 'positive',
  promising: 'info',
  on_trial: 'info',
  not_yet: 'negative',
};

export interface Verdict {
  level: VerdictLevel;
  label: string;
  tone: VerdictTone;
  /** Why, in plain sentences, the most important first. */
  reasons: string[];
}

/** Its trial (test book) result, when it has one. */
export interface TrialResult {
  total_return: number | null;
  max_drawdown: number | null;
  days: number;
  /** Too few days to quote the result (REQ-STRAT-STATE-4): its reasons leave it out. */
  too_early?: boolean;
}

export interface VerdictInput {
  status: StrategyStatus;
  /** The go-live check, when it ran (not for a retired strategy). */
  golive: GoLiveReport | null;
  trial?: TrialResult | null;
  /** Robustness tests passed and run, when known. */
  tests?: { passed: number; total: number } | null;
  /** The go-live verdict alone, when the full report is not at hand (Leaderboard). */
  golivePassed?: boolean | null;
}

/** Checks whose failure says the strategy did badly, not just that it is young. */
const BAD_SIGNS = new Set<GoLiveCheckView['name']>([
  'max_drawdown',
  'max_drift',
  'survival',
  'within_mc_band',
  'quit_rule',
]);

const NO_TESTS = msg('No robustness tests yet. Run a Lab test to add them.');
const APPROVAL = msg('Approval comes after the approval check.');

function count(v: number | null | undefined): string {
  return formatNumber(v, { digits: 0 });
}

function pct(v: number | null | undefined, signed = false): string {
  return formatPercent(v === 0 ? 0 : v, { signed });
}

/**
 * Both figures are known, so a sentence can quote them. Robustness tests
 * with a limit of 0 (none on record) are not measured: no tests is missing
 * data, not a bad result (R03).
 */
function measured(c: GoLiveCheckView): boolean {
  if (c.name === 'survival' && !c.limit) return false;
  return c.value != null && c.limit != null;
}

/**
 * A failing check that shows the strategy did badly. One without figures
 * only says there is no data yet, so it counts as "needs more data".
 */
export function isBadSign(c: GoLiveCheckView): boolean {
  return !c.passed && BAD_SIGNS.has(c.name) && measured(c);
}

/**
 * An approved strategy is checked on what it traded since its approval, not
 * on its test book: other days and other trades than its trial's. Those
 * checks have their own names, so a page never shows two counts under the
 * one name "Trial days" (U-06).
 */
export function sinceApproval(source: GoLiveReport['source'] | undefined): boolean {
  return source === 'sleeve' || source === 'portfolio';
}

/** Why one failing check matters, in one plain sentence. */
export function failReason(c: GoLiveCheckView, source?: GoLiveReport['source']): string {
  const known = measured(c);
  // An approved strategy is checked on what it traded since then (U-06).
  if (known && sinceApproval(source)) {
    const values = { value: count(c.value), limit: count(c.limit) };
    if (c.name === 'min_days') {
      return c.value === 1
        ? t('Since its approval it traded on 1 day, and the check asks for {limit}.', values)
        : t(
            'Since its approval it traded on {value} days, and the check asks for {limit}.',
            values,
          );
    }
    if (c.name === 'min_trades') {
      return c.value === 1
        ? t('Since its approval it made 1 trade, and the check asks for {limit}.', values)
        : t('Since its approval it made {value} trades, and the check asks for {limit}.', values);
    }
    if (c.name === 'max_drawdown') {
      return t('Its worst drop since approval, {value}, is deeper than the {limit} allowed.', {
        value: pct(c.value),
        limit: pct(c.limit),
      });
    }
  }
  switch (c.name) {
    case 'status':
      return t('It is not on trial, so it has no trial record.');
    case 'min_days':
      return known
        ? t('It has {value} of the {limit} trial days it needs.', {
            value: count(c.value),
            limit: count(c.limit),
          })
        : t('It has no trial days yet.');
    case 'min_trades':
      return known
        ? t('It made {value} of the {limit} trial trades it needs.', {
            value: count(c.value),
            limit: count(c.limit),
          })
        : t('It has made no trial trades yet.');
    case 'max_drawdown':
      return known
        ? t('Its worst drop on trial, {value}, is deeper than the {limit} allowed.', {
            value: pct(c.value),
            limit: pct(c.limit),
          })
        : t('Its worst drop on trial is not known yet.');
    case 'max_drift':
      return known
        ? t(
            'Its trial return is {value} away from what its backtest expects, more than the {limit} allowed.',
            { value: pct(c.value, true), limit: pct(c.limit) },
          )
        : t('Its trial return cannot be compared with its backtest yet.');
    case 'survival':
      return known
        ? t('It passed {value} of {limit} robustness tests. It needs to pass all of them.', {
            value: count(c.value),
            limit: count(c.limit),
          })
        : t(NO_TESTS);
    case 'within_mc_band':
      return known
        ? t('Its drop on trial is worse than its backtest says is likely.')
        : t('There is not enough trial data to compare its drops with its backtest.');
    case 'quit_rule':
      return known
        ? t('Its drop on trial reached the point where the plan says to stop it.')
        : t('There is not enough trial data to check its drops against the plan.');
    case 'promotion_preset':
      return t('The full robustness tests have not run yet.');
    case 'nonzero_costs':
      return t(
        'Its backtest did not count trading costs, so its results look better than they are.',
      );
    case 'hypothesis_recorded':
      return t('Nobody has written down why it should work.');
    case 'backtest_min_trades':
      return known
        ? t('Its backtest closed {value} trades, fewer than the {limit} needed to trust it.', {
            value: count(c.value),
            limit: count(c.limit),
          })
        : t('Its backtest has no closed trades on record.');
    case 'crisis_window':
      return t('Nobody has checked yet whether its backtest went through a market crisis.');
    case 'short_borrow_costs':
      return known
        ? t('It does not hold up once its backtest pays a realistic fee to borrow shares.')
        : t('Its backtest has not been tested with a fee for borrowing shares.');
  }
  return goliveDetail(c.detail);
}

function trialLine(trial: TrialResult): string {
  const ret = trial.total_return ?? 0;
  const values = {
    days: trial.days,
    pct: ret >= 0 ? pct(ret, true) : pct(Math.abs(ret)),
    drop: pct(trial.max_drawdown),
  };
  const one = trial.days === 1;
  if (trial.max_drawdown != null) {
    if (ret >= 0) {
      return one
        ? t('On paper it made {pct} over 1 day, with a worst drop of {drop}.', values)
        : t('On paper it made {pct} over {days} days, with a worst drop of {drop}.', values);
    }
    return one
      ? t('On paper it lost {pct} over 1 day, with a worst drop of {drop}.', values)
      : t('On paper it lost {pct} over {days} days, with a worst drop of {drop}.', values);
  }
  if (ret >= 0) {
    return one
      ? t('On paper it made {pct} over 1 day.', values)
      : t('On paper it made {pct} over {days} days.', values);
  }
  return one
    ? t('On paper it lost {pct} over 1 day.', values)
    : t('On paper it lost {pct} over {days} days.', values);
}

function verdict(level: VerdictLevel, reasons: string[]): Verdict {
  return { level, label: t(VERDICT_WORDS[level]), tone: VERDICT_TONES[level], reasons };
}

/**
 * The verdict: Not good enough yet when a check shows a bad sign (a deep
 * drop, drift from its backtest, a failed robustness test), Worth following
 * when the go-live check passed and it has not lost money on trial, and
 * Promising, needs more data otherwise (too few days or trades, tests still
 * to run).
 */
export function strategyVerdict(input: VerdictInput): Verdict {
  const trial = input.trial && input.trial.days > 0 && !input.trial.too_early ? input.trial : null;
  const lost = trial != null && (trial.total_return ?? 0) < 0;
  const g = input.golive;

  if (g) {
    const failing = g.checks.filter((c) => !c.passed && c.name !== 'status');
    const why = (c: GoLiveCheckView) => failReason(c, g.source);
    const bad = failing.filter(isBadSign);
    const young = failing.filter((c) => !isBadSign(c));
    if (bad.length) {
      return verdict('not_yet', [
        ...bad.map(why),
        ...(trial ? [trialLine(trial)] : []),
        ...young.map(why),
      ]);
    }
    if (g.passed && !lost) {
      return verdict('worth', [
        t('It passed all {n} checks of the approval check.', { n: g.checks.length }),
        ...(trial ? [trialLine(trial)] : []),
      ]);
    }
    if (input.status === 'shadow') {
      // On trial is the normal state (R03): say how far the trial is.
      const days = g.checks.find((c) => c.name === 'min_days');
      const head =
        days && !days.passed && measured(days)
          ? `${t('On trial: {value} of {limit} days.', {
              value: count(days.value),
              limit: count(days.limit),
            })} ${t(APPROVAL)}`
          : `${t('On trial.')} ${t(APPROVAL)}`;
      const rest = young.filter((c) => c.name !== 'min_days').map(why);
      if (trial) {
        rest.unshift(lost ? `${trialLine(trial)} ${t('Give it more time.')}` : trialLine(trial));
      }
      return verdict('on_trial', [head, ...rest]);
    }
    const reasons = young.map(why);
    if (lost && trial) reasons.unshift(`${trialLine(trial)} ${t('Give it more time.')}`);
    else if (trial) reasons.push(trialLine(trial));
    if (!reasons.length) reasons.push(t('It needs a longer trial before anyone can judge it.'));
    return verdict('promising', reasons);
  }

  const tests = input.tests;
  const failedTests = tests && tests.total > 0 ? tests.total - tests.passed : 0;
  if (failedTests > 0) {
    return verdict('not_yet', [
      t('It failed {failed} of {total} robustness tests.', {
        failed: failedTests,
        total: tests!.total,
      }),
      ...(trial ? [trialLine(trial)] : []),
    ]);
  }
  if (input.golivePassed === true && !lost) {
    return verdict('worth', [
      t('It passed the approval check.'),
      ...(trial ? [trialLine(trial)] : []),
    ]);
  }
  const onTrial = input.status === 'shadow';
  const reasons: string[] = onTrial ? [`${t('On trial.')} ${t(APPROVAL)}`] : [];
  if (trial) {
    reasons.push(lost ? `${trialLine(trial)} ${t('Give it more time.')}` : trialLine(trial));
  } else if (input.trial?.too_early && input.trial.days > 0) {
    reasons.push(t('It is too early to judge its trial result.'));
  } else reasons.push(t('It has no trial record yet.'));
  if (tests && tests.total > 0) {
    reasons.push(t('It passed all {n} robustness tests.', { n: tests.total }));
  } else reasons.push(t(NO_TESTS));
  if (input.golivePassed === false && !onTrial) {
    reasons.push(t('It has not passed the approval check yet.'));
  }
  return verdict(onTrial ? 'on_trial' : 'promising', reasons);
}
