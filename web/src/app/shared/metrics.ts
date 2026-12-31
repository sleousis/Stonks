import { MISSING, formatNumber, formatPercent } from '../core/format/format';
import { msg, t } from '../core/i18n/translate';

/**
 * Formatting and labels for the metric maps the API returns (survival
 * reports, benchmark stats). The API sends non-finite values as `null`;
 * they show as the console's one empty mark, the en dash, which
 * `<app-value>` reads out as "Not available" (F115), never as 0.
 */
export const NA = MISSING;

/**
 * Keys shown as percentages (the API sends fractions), also with a held-out,
 * in-sample or stitched suffix (`max_drawdown_oos`, `cagr_oos_stitched`).
 */
const PERCENT_KEY =
  /(return|returns|drawdown|_dd|share|cagr|cagr_oos|cagr_mean|ruin|prob_profit|cost_drag_annual|alpha_annual|tracking_error|var_95|es_95|exposure|win_rate|ratio_pct|fee_rate)(_oos|_is|_stitched)?$/;
const MULTIPLE_KEY =
  /(break_even_multiple|stress_multiplier|capture|return_to_dd|turnover_annual)$/;
const FLAG_KEY = /^(used_realistic_costs)$/;

export function formatMetric(key: string, value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return NA;
  if (FLAG_KEY.test(key)) return value ? t('Yes') : t('No');
  if (MULTIPLE_KEY.test(key)) return `${formatNumber(value, { digits: 2 })}×`;
  if (PERCENT_KEY.test(key)) return formatPercent(value);
  if (/p_value$/.test(key)) return formatNumber(value, { digits: 3 });
  return formatNumber(value, { digits: Number.isInteger(value) ? 0 : 3 });
}

const LABELS: Record<string, string> = {
  is_score: msg('Past score'),
  oos_score: msg('Score on unseen data'),
  p_value: msg('Chance it is luck'),
  n_splits: msg('Retest periods'),
  n_folds: msg('Retest periods'),
  n_bars: msg('Data points tested'),
  sharpe_oos: msg('Sharpe on unseen data'),
  cagr_oos: msg('Yearly return on unseen data'),
  max_drawdown_oos: msg('Worst drop on unseen data'),
  final_return_oos: msg('Return on unseen data'),
  psr: msg('Probabilistic Sharpe vs target'),
  psr0: msg('Probabilistic Sharpe'),
  psr0_stitched: msg('Probabilistic Sharpe across retests'),
  dsr: msg('Deflated Sharpe'),
  skew: msg('Skew of returns'),
  kurtosis: msg('Fat tails of returns'),
  rho: msg('Day to day carry-over'),
  var_sr: msg('Sharpe variance'),
  sr0_per_bar: msg('Luck threshold per bar'),
  n_trials: msg('Settings tried'),
  n_trials_run: msg('Settings tried this run'),
  n_trials_usable: msg('Usable settings'),
  n_eff: msg('Independent settings'),
  n_trades: msg('Trades'),
  pbo: msg('Chance the best setting was luck'),
  spa_p: msg('SPA p-value'),
  spa_p_lower: msg('SPA p-value (lower)'),
  spa_p_upper: msg('SPA p-value (upper)'),
  reality_check_p: msg('Reality Check p-value'),
  romano_wolf_rejected: msg('Settings that beat cash'),
  selected_rejected: msg('Chosen setting beats cash'),
  selected_p: msg('Chosen setting adjusted p-value'),
  n_family_runs: msg('Runs in the family'),
  degradation_slope: msg('Drop from past to new data'),
  p_loss: msg('Chance of a loss on unseen data'),
  risk_of_ruin: msg('Risk of ruin'),
  median_max_dd: msg('Typical worst drop'),
  p95_max_dd: msg('Bad case worst drop'),
  median_return: msg('Typical return'),
  p05_return: msg('Bad case return'),
  p95_return: msg('Good case return'),
  return_to_dd: msg('Return to drawdown'),
  prob_profit: msg('Chance of profit'),
  break_even_multiple: msg('Costs it can bear'),
  cost_sr: msg('Sharpe lost to costs'),
  cost_sr_limit: msg('Most Sharpe costs may take'),
  cost_drag_annual: msg('Cost drag per year'),
  turnover_annual: msg('Turnover per year'),
  used_realistic_costs: msg('Realistic costs'),
  borrow_fee_rate: msg('Borrow fee per year'),
  borrow_stress_multiplier: msg('Borrow fee stress'),
  sharpe_borrow_stress: msg('Sharpe at higher borrow fees'),
  financing_paid: msg('Financing paid'),
  sharpe_std: msg('Spread of scores between periods'),
  sharpe_min: msg('Worst period score'),
  sharpe_max: msg('Best period score'),
  max_sharpe_std: msg('Most spread allowed'),
  min_period_sharpe: msg('Lowest period score allowed'),
  n_windows: msg('Periods checked'),
  cuts: msg('Days checked'),
  signals_checked: msg('Signals checked'),
  lookahead_mismatches: msg('Signals that changed'),
  lookahead_share: msg('Share of signals that changed'),
  random_signals: msg('Signals that came out at random'),
  warmup_bars: msg('Bars of history kept'),
  warmup_checked: msg('Signals checked with less history'),
  warmup_mismatches: msg('Changed with less history'),
  warmup_share: msg('Share changed with less history'),
  correlation_mean: msg('Average match with noisy prices'),
  correlation_min: msg('Lowest match with noisy prices'),
  level_correlation_min: msg('Lowest value match with noisy prices'),
  levels_tested: msg('Noise levels tried'),
  wfe: msg('Share of past return kept'),
  sharpe_stitched: msg('Sharpe across all retests'),
  cagr_oos_stitched: msg('Yearly return across all retests'),
  oos_score_mean: msg('Average retest score'),
  is_score_mean: msg('Average past score'),
  is_cagr_mean: msg('Average past yearly return'),
  positive_share: msg('Retests that made money'),
  matrix_pass_share: msg('Retest lengths passed'),
  matrix_cells: msg('Retest lengths tried'),
  matrix_cells_passed: msg('Retest lengths that passed'),
  n_bars_stitched: msg('Data points across retests'),
  excess_cagr: msg('Yearly return above the benchmark'),
  benchmark_cagr: msg('Benchmark yearly return'),
  benchmark_max_dd: msg('Benchmark worst drop'),
  information_ratio: msg('Information ratio'),
  alpha_annual: msg('Alpha per year'),
  alpha_tstat: msg('Alpha t-stat'),
  beta: msg('Beta'),
  up_capture: msg('Up capture'),
  down_capture: msg('Down capture'),
  tracking_error: msg('Tracking error'),
  sr_per_bar: msg('Sharpe per bar'),
  sharpe_se: msg('Sharpe standard error'),
  min_trl_bars: msg('Shortest track record needed (bars)'),
  sharpe_ci_low: msg('Sharpe range, low'),
  sharpe_ci_high: msg('Sharpe range, high'),
  trade_expectancy: msg('Average result per trade'),
  n_tickers: msg('Tickers'),
  n_dates: msg('Dates checked'),
  ic_estimate: msg('Ranking skill'),
  ic_horizon: msg('Days ahead checked'),
  score_turnover: msg('Score turnover'),
  top_quantile_turnover: msg('Top group turnover'),
  lot_orders: msg('Orders'),
  lot_rounded_orders: msg('Orders rounded to whole shares'),
  lot_skipped_orders: msg('Orders too small to place'),
  lot_skipped_share: msg('Share of orders too small'),
  lot_skipped_notional: msg('Value of orders too small'),
  lot_mean_drift: msg('Average drift from rounding'),
  lot_max_drift: msg('Largest drift from rounding'),
  min_capital: msg('Smallest account that works'),
};

/** Keys with a number in them: walk-forward folds, matrix cells, IC horizons. */
const PATTERN_LABELS: readonly [RegExp, (m: RegExpExecArray) => string][] = [
  [/^sharpe_(\d+(?:\.\d+)?)x$/, (m) => t('Sharpe at {x}× costs', { x: m[1] })],
  [/^fold(\d+)_oos_score$/, (m) => t('Retest {n} score', { n: +m[1] + 1 })],
  [/^fold(\d+)_is_score$/, (m) => t('Retest {n} past score', { n: +m[1] + 1 })],
  [/^fold(\d+)_max_drawdown_oos$/, (m) => t('Retest {n} worst drop', { n: +m[1] + 1 })],
  [/^fold(\d+)_cagr_oos$/, (m) => t('Retest {n} yearly return', { n: +m[1] + 1 })],
  [/^fold(\d+)_cagr_is$/, (m) => t('Retest {n} past yearly return', { n: +m[1] + 1 })],
  [/^matrix_(\d+)x(\d+)_passed$/, (m) => t('{a} by {b} bar retest passed', { a: m[1], b: m[2] })],
  [
    /^matrix_(\d+)x(\d+)_wfe$/,
    (m) => t('{a} by {b} bar retest, past return kept', { a: m[1], b: m[2] }),
  ],
  [
    /^ic_mean_h(\d+)$/,
    (m) =>
      m[1] === '1'
        ? t('Ranking skill 1 day ahead')
        : t('Ranking skill {n} days ahead', { n: m[1] }),
  ],
  [
    /^icir_h(\d+)$/,
    (m) =>
      m[1] === '1'
        ? t('Ranking steadiness 1 day ahead')
        : t('Ranking steadiness {n} days ahead', { n: m[1] }),
  ],
  [
    /^ic_t_hac_h(\d+)$/,
    (m) =>
      m[1] === '1'
        ? t('Ranking t-stat 1 day ahead')
        : t('Ranking t-stat {n} days ahead', { n: m[1] }),
  ],
  [
    /^spread_h(\d+)$/,
    (m) =>
      m[1] === '1'
        ? t('Top minus bottom 1 day ahead')
        : t('Top minus bottom {n} days ahead', { n: m[1] }),
  ],
];

export function humanizeKey(key: string): string {
  const words = key.replace(/_/g, ' ').trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : key;
}

export function metricLabel(key: string): string {
  if (LABELS[key]) return t(LABELS[key]);
  for (const [pattern, label] of PATTERN_LABELS) {
    const m = pattern.exec(key);
    if (m) return label(m);
  }
  return humanizeKey(key);
}

/**
 * The few figures that decide each survival test, shown first; the rest
 * sit behind "All figures".
 */
export const KEY_METRICS: Record<string, readonly string[]> = {
  oos: ['sharpe_oos', 'psr0', 'cagr_oos', 'max_drawdown_oos', 'n_trades'],
  deflated_sharpe: ['dsr', 'n_trials', 'n_eff', 'psr0'],
  pbo: ['pbo', 'p_loss', 'degradation_slope', 'n_trials'],
  data_snooping: [
    'spa_p',
    'reality_check_p',
    'romano_wolf_rejected',
    'selected_rejected',
    'n_trials',
  ],
  mc_trades: [
    'p95_max_dd',
    'median_max_dd',
    'risk_of_ruin',
    'prob_profit',
    'p05_return',
    'p95_return',
  ],
  cost_stress: ['break_even_multiple', 'sharpe_1x', 'sharpe_2x', 'cost_sr', 'cost_drag_annual'],
  walk_forward: ['wfe', 'sharpe_stitched', 'positive_share', 'n_folds', 'matrix_pass_share'],
  benchmark_relative: ['excess_cagr', 'information_ratio', 'beta', 'alpha_annual'],
  mcpt: ['p_value'],
  permutation: ['p_value'],
  walk_forward_mcpt: ['p_value'],
  lookahead: ['cuts', 'signals_checked', 'lookahead_mismatches', 'random_signals'],
};

export interface MetricView {
  key: string;
  label: string;
  value: string;
}

/** Split a test's metrics into the key figures and the rest. */
export function splitMetrics(
  testId: string,
  metrics: Record<string, number | null>,
): { key: MetricView[]; rest: MetricView[] } {
  const view = (key: string): MetricView => ({
    key,
    label: metricLabel(key),
    value: formatMetric(key, metrics[key]),
  });
  const wanted = (KEY_METRICS[testId] ?? []).filter((k) => k in metrics);
  const keys = wanted.length ? wanted : Object.keys(metrics).slice(0, 4);
  return {
    key: keys.map(view),
    rest: Object.keys(metrics)
      .filter((k) => !keys.includes(k))
      .map(view),
  };
}
