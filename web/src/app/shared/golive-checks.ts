import type { GoLiveCheckView, GoLiveReport, PromotionChecklistView } from '../api/models';
import { MISSING, formatMoney, formatNumber, formatPercent } from '../core/format/format';
import { msg, t } from '../core/i18n/translate';
import { toTraderWords } from './governance-labels';
import { failReason, sinceApproval } from './strategy-verdict';

export type GoLiveCheckName = GoLiveCheckView['name'];

/** Plain names for the gate's checks (src/stonks/production/golive.py). */
export const CHECK_LABELS: Record<GoLiveCheckName, string> = {
  status: msg('Status'),
  min_days: msg('Trial days'),
  max_drawdown: msg('Trial drawdown'),
  max_drift: msg('Drift from backtest'),
  min_trades: msg('Trial trades'),
  survival: msg('Quick tests'),
  within_mc_band: msg('Drops as the backtest expects'),
  quit_rule: msg('Stop point not reached'),
  promotion_preset: msg('Full test suite'),
  nonzero_costs: msg('Realistic costs'),
  hypothesis_recorded: msg('Hypothesis'),
  backtest_min_trades: msg('Backtest trades'),
  short_borrow_costs: msg('Borrowing costs'),
  crisis_window: msg('Seen through a crisis'),
};

/** What each check measures, in one sentence. */
export const CHECK_MEASURES: Record<GoLiveCheckName, string> = {
  status: msg('The strategy is on trial or approved, so it has a trial record.'),
  min_days: msg('Distinct days with a value on its test book.'),
  max_drawdown: msg('Deepest fall from a high during the trial.'),
  max_drift: msg('Gap between the trial return and the return its out-of-sample backtest expects.'),
  min_trades: msg('Filled trades on its test book during the trial.'),
  survival: msg('Every stored robustness test passed.'),
  within_mc_band: msg('Trial drawdown stays inside the Monte Carlo band from the backtest.'),
  quit_rule: msg('Drawdown stays below 1.5x the backtest worst or the Monte Carlo limit.'),
  promotion_preset: msg('The full robustness tests have run.'),
  nonzero_costs: msg('The backtest used realistic, non-zero trading costs.'),
  hypothesis_recorded: msg('A written hypothesis explains why the strategy should work.'),
  backtest_min_trades: msg('The backtest closed enough trades to trust its statistics.'),
  short_borrow_costs: msg(
    'The backtest paid a realistic fee to borrow the shares it sold short, and still held up at three times that fee.',
  ),
  crisis_window: msg(
    'The backtest went through at least one past market crisis, where the price history reaches one.',
  ),
};

export interface CheckRow {
  name: GoLiveCheckName;
  label: string;
  passed: boolean;
  /**
   * A measured bad result (red Failed). An open check that only waits for
   * data or time is not failed: it reads a neutral Not yet (F51).
   */
  failed: boolean;
  measures: string;
  value: string;
  limit: string;
  detail: string;
  /** How to fix it when it fails (needs the strategy id). */
  fix: CheckFix | null;
}

function count(v: number | null | undefined): string {
  return formatNumber(v, { digits: 0 });
}

function atLeast(v: number | null, unit = ''): string {
  return v == null ? MISSING : `≥ ${count(v)}${unit}`;
}

/** A drawdown the gate reports as -0 for a flat period: show 0.00%. */
function drawdown(v: number | null): string {
  return formatPercent(v === 0 ? 0 : v);
}

/** The value of an open check that waits for data, never a red 0.00% (F51). */
export const NOT_YET = msg('Not yet');

const APPROVED_LABELS: Partial<Record<GoLiveCheckName, string>> = {
  min_days: msg('Days traded since approval'),
  min_trades: msg('Trades since approval'),
  max_drawdown: msg('Worst drop since approval'),
};

const APPROVED_MEASURES: Partial<Record<GoLiveCheckName, string>> = {
  min_days: msg('Distinct days with a value in the shared portfolio since it was approved.'),
  min_trades: msg('Filled trades in the shared portfolio since it was approved.'),
  max_drawdown: msg('Deepest fall from a high since it was approved.'),
};

/** A check's plain name in the console language. */
export function checkName(name: GoLiveCheckName, source?: GoLiveReport['source']): string {
  const label = (sinceApproval(source) && APPROVED_LABELS[name]) || CHECK_LABELS[name];
  return label ? t(label) : name;
}

/** What a check measures, in one sentence. */
function checkMeasure(name: GoLiveCheckName, source?: GoLiveReport['source']): string {
  const text = (sinceApproval(source) && APPROVED_MEASURES[name]) || CHECK_MEASURES[name];
  return text ? t(text) : '';
}

/** A check's value and limit as the gate compares them. */
export function checkRow(
  c: GoLiveCheckView,
  strategyId?: string,
  source?: GoLiveReport['source'],
): CheckRow {
  const failed = isFailedCheck(c);
  let value = MISSING;
  let limit = MISSING;
  switch (c.name) {
    case 'min_days':
    case 'min_trades':
    case 'backtest_min_trades':
      value = count(c.value);
      limit = atLeast(c.limit);
      break;
    case 'max_drawdown':
    case 'within_mc_band':
    case 'quit_rule':
      value = drawdown(c.value);
      limit = c.limit == null ? MISSING : `≤ ${formatPercent(c.limit)}`;
      break;
    case 'max_drift':
      value = formatPercent(c.value, { signed: true });
      limit = c.limit == null ? MISSING : `± ${formatPercent(c.limit)}`;
      break;
    case 'survival':
    case 'promotion_preset':
      value =
        c.value == null || c.limit == null
          ? MISSING
          : t('{value} of {limit}', { value: count(c.value), limit: count(c.limit) });
      limit = c.name === 'survival' ? t('all passed') : t('all on record');
      break;
    case 'nonzero_costs':
      value = c.value == null ? MISSING : t('{n} non-zero', { n: count(c.value) });
      limit = atLeast(c.limit, ` ${t('non-zero')}`);
      break;
    case 'hypothesis_recorded':
      value = c.value == null ? MISSING : t('{n} chars', { n: count(c.value) });
      limit = atLeast(c.limit, ` ${t('chars')}`);
      break;
    case 'crisis_window':
      value = c.value == null ? MISSING : count(c.value);
      limit = atLeast(c.limit);
      break;
    case 'status':
    case 'short_borrow_costs':
      break;
  }
  // A measured check that failed without a measurement: its data is missing.
  if (!c.passed && !failed && MEASURED_CHECKS.has(c.name)) value = t(NOT_YET);
  return {
    name: c.name,
    label: checkName(c.name, source),
    passed: c.passed,
    failed,
    measures: checkMeasure(c.name, source),
    value,
    limit,
    detail: sinceApproval(source)
      ? toTraderWords(c.detail).replace(/ on trial\b/g, ' since approval')
      : toTraderWords(c.detail),
    fix: strategyId ? checkFix(c, strategyId, source) : null,
  };
}

/** How to fix a failing check (UX-28): a link to the tool, or how long to wait. */
export interface CheckFix {
  text: string;
  link?: { label: string; commands: string[]; query?: Record<string, string> };
}

/** Lab with the strategy and the full test suite picked. */
function labFix(strategyId: string, text: string, label: string): CheckFix {
  return {
    text,
    link: { label, commands: ['/lab'], query: { strategy: strategyId, preset: 'promotion' } },
  };
}

/** The next step for a failing check, or null when it passes or only time and care help. */
export function checkFix(
  c: GoLiveCheckView,
  strategyId: string,
  source?: GoLiveReport['source'],
): CheckFix | null {
  if (c.passed) return null;
  if (sinceApproval(source) && (c.name === 'min_days' || c.name === 'min_trades')) {
    return { text: t('This fills up by itself as it trades.') };
  }
  const short = c.value != null && c.limit != null ? Math.ceil(c.limit - c.value) : null;
  switch (c.name) {
    case 'status':
      return { text: t('Put it on trial first.') };
    case 'min_days':
      return short && short > 0
        ? {
            text:
              short === 1
                ? t('About 1 more trading day on trial.')
                : t('About {n} more trading days on trial.', { n: short }),
          }
        : { text: t('Keep it on trial for a few more trading days.') };
    case 'min_trades':
      return short && short > 0
        ? {
            text:
              short === 1
                ? t('1 more trial trade needed. Keep it on trial.')
                : t('{n} more trial trades needed. Keep it on trial.', { n: short }),
          }
        : { text: t('Keep it on trial until it trades more.') };
    case 'max_drawdown':
    case 'within_mc_band':
    case 'quit_rule':
    case 'max_drift':
      return {
        text: t('Keep it on trial and watch it, or retire it if it keeps falling behind.'),
      };
    case 'survival':
    case 'promotion_preset':
      return labFix(
        strategyId,
        t('Run the full robustness tests in Lab.'),
        t('Run the full tests in Lab'),
      );
    case 'nonzero_costs':
      return labFix(
        strategyId,
        t('Test it again in Lab with trading costs on.'),
        t('Test with costs in Lab'),
      );
    case 'backtest_min_trades':
      return labFix(
        strategyId,
        t('Test it in Lab over a longer window so it closes more trades.'),
        t('Test again in Lab'),
      );
    case 'crisis_window':
      return labFix(
        strategyId,
        t('Run the full robustness tests in Lab. They replay past market crises.'),
        t('Run the full tests in Lab'),
      );
    case 'short_borrow_costs':
      return labFix(
        strategyId,
        t('Test it again in Lab with a realistic fee for borrowing shares.'),
        t('Test with costs in Lab'),
      );
    case 'hypothesis_recorded':
      return labFix(
        strategyId,
        t('Write why it should work when you run it in Lab.'),
        t('Add it in Lab'),
      );
  }
  return null;
}

export function failingChecks(report: GoLiveReport): CheckRow[] {
  return report.checks
    .filter((c) => !c.passed)
    .map((c) => checkRow(c, report.strategy_id, report.source));
}

export interface ChecklistItem {
  key: keyof PromotionChecklistView;
  label: string;
  /** Glossary term for the help tip. */
  help: string | null;
  value: string;
  /** Long text (hypothesis, premortem) renders as a paragraph. */
  text: boolean;
  recorded: boolean;
}

/**
 * The checklist a reviewer reads before approving (it never
 * changes the verdict). A missing figure is the en dash, read out as "Not
 * available"; missing text shows as "Not recorded".
 */
export function checklistItems(c: PromotionChecklistView | undefined): ChecklistItem[] {
  const list = c ?? {};
  const item = (
    key: keyof PromotionChecklistView,
    label: string,
    help: string | null,
    format: (v: number) => string,
  ): ChecklistItem => {
    const v = list[key];
    const recorded = typeof v === 'number' && Number.isFinite(v);
    return {
      key,
      label: t(label),
      help,
      value: recorded ? format(v) : MISSING,
      text: false,
      recorded,
    };
  };
  const text = (key: 'hypothesis' | 'premortem', label: string): ChecklistItem => {
    const v = (list[key] ?? '').trim();
    return {
      key,
      label: t(label),
      help: key,
      value: v || t('Not recorded'),
      text: true,
      recorded: !!v,
    };
  };
  return [
    item('n_trials_class', msg('Trials of this class'), 'trials_class', (v) => count(v)),
    item('dsr', msg('Deflated Sharpe'), 'deflated_sharpe', (v) => formatNumber(v, { digits: 3 })),
    item('pbo', 'PBO', 'pbo', (v) => formatNumber(v, { digits: 3 })),
    item('excess_cagr', msg('Excess CAGR'), 'excess_cagr', (v) =>
      formatPercent(v, { signed: true }),
    ),
    item('min_capital', msg('Minimum capital'), 'min_capital', (v) =>
      formatMoney(v, { currency: list.currency, compact: true }),
    ),
    item('lot_skipped_share', msg('Skipped by whole shares'), 'min_capital', (v) =>
      formatPercent(v),
    ),
    text('hypothesis', msg('Hypothesis')),
    text('premortem', msg('Premortem')),
  ];
}

/** Checks for the system and reviewers, never shown to a trader (R13). */
const INTERNAL_CHECKS = new Set<GoLiveCheckName>(['status', 'hypothesis_recorded']);

/** A failing check in one plain sentence, with how to fix it. */
export interface TraderCheck {
  name: GoLiveCheckName;
  label: string;
  sentence: string;
  fix: CheckFix | null;
  /** A measured bad result (red "Failed"), not only "not yet". */
  failed: boolean;
}

/**
 * Checks whose limit measures a bad result (a drop too deep, drift too
 * wide). Every other open check only needs time or a step (more trial days,
 * a full test run), so it reads as a neutral "Not yet".
 */
const MEASURED_CHECKS: ReadonlySet<string> = new Set([
  'max_drawdown',
  'within_mc_band',
  'quit_rule',
  'max_drift',
]);

/**
 * True when an open check measured a bad result. The server also fails
 * these checks while their data is missing (no paper days yet, no Monte
 * Carlo report, no backtest drawdown): those stay "Not yet". The Monte Carlo
 * band can also fail on its return floor, so any measured miss counts there.
 */
export function isFailedCheck(c: GoLiveCheckView): boolean {
  if (c.passed || !MEASURED_CHECKS.has(c.name)) return false;
  if (c.value == null || c.limit == null) return false;
  return c.name === 'within_mc_band' || Math.abs(c.value) > c.limit;
}

/**
 * The go-live check as a trader reads it (R13): only the failing checks,
 * each one sentence, and the passing ones as a count. Internal checks
 * (status, the hypothesis length) are left out.
 */
export function traderChecks(report: GoLiveReport): {
  failing: TraderCheck[];
  passed: number;
  total: number;
} {
  const shown = report.checks.filter((c) => !INTERNAL_CHECKS.has(c.name));
  const failing = shown
    .filter((c) => !c.passed)
    .map((c) => ({
      name: c.name,
      label: checkName(c.name, report.source),
      sentence: failReason(c, report.source),
      fix: checkFix(c, report.strategy_id, report.source),
      failed: isFailedCheck(c),
    }));
  return { failing, passed: shown.length - failing.length, total: shown.length };
}
