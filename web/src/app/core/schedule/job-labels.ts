import type { ScheduledJobView } from '../../api/models';
import { humanize } from '../../shared/ui/param-form/param-spec';
import { msg, t } from '../i18n/translate';

/**
 * Trader words for a scheduled job's action (UX-08). The strip, Today, the
 * command palette and the Schedule page all name jobs through here, so the
 * trading run is never called "Tick".
 */
export const JOB_LABELS: Readonly<Record<string, string>> = {
  tick: msg('Trading run'),
  ingest_prices: msg('Price update'),
  ingest_metadata: msg('Company data update'),
  universes_refresh: msg('Universe update'),
  connections_sync: msg('Broker sync'),
  algo_slices: msg('Order slicing'),
  lab_verify: msg('Recheck lab results'),
  ideas_recheck: msg('Recheck built-in ideas'),
  briefings: msg('Briefing'),
  screen_alerts: msg('Screen alerts'),
  price_check: msg('Price check'),
  health: msg('Health check'),
  report: msg('Daily report'),
  backup: msg('Backup'),
  offsite_backup: msg('Backup off the machine'),
  restore_drill: msg('Restore drill'),
  broker_health: msg('Broker gateway check'),
  ibkr_reauth_reminder: msg('Broker sign-in reminder'),
  ingest_borrow: msg('Borrow rates update'),
  ingest_fx: msg('Exchange rates update'),
  price_alerts: msg('Price alerts'),
  notification_digest: msg('Daily alert summaries'),
  model_retrain: msg('Model retraining'),
  record_updates: msg('Monthly update of public records'),
  trial_reruns: msg('Weekly rerun of strategies on trial'),
  live_reconcile: msg('Broker check'),
  calendars_refresh: msg('Calendar update'),
  live_submit: msg('Send approved orders'),
  plans: msg('Regular investing plans'),
  futures_roll: msg('Paper futures rolls'),
  live_stops: msg('Protective stops'),
  stop_watch: msg('Positions without a stop'),
  options_live: msg('Options expiries and rolls'),
  options_strategies: msg('Options strategies'),
  exchange_checks: msg('Crypto exchange checks'),
  live_gate_days: msg('Stage progress'),
  live_margin: msg('Margin check'),
  engine_start: msg('Intraday engine start'),
  engine_stop: msg('Intraday engine stop'),
  stream_final: msg('Final prices of the day'),
  controls_review: msg('Controls review reminder'),
};

/**
 * Words for default jobs that share an action, so the two broker checks
 * and the two options jobs never read alike.
 */
export const JOB_NAME_LABELS: Readonly<Record<string, string>> = {
  live_sod_check: msg('Broker check before the open'),
  live_eod_check: msg('Broker check after the close'),
  live_submit_recheck: msg('Check held orders again'),
  live_submit_last_check: msg('Last check of held orders'),
  crypto_live_submit: msg('Send approved coin orders'),
  crypto_live_submit_recheck: msg('Check held coin orders again'),
  crypto_live_submit_last_check: msg('Last check of held coin orders'),
  crypto_reconcile: msg('Broker check for coins'),
  options_expiry_watch: msg('Options expiry watch'),
  price_alerts_intraday: msg('Price alerts during the day'),
  briefing_pre_open: msg('Morning briefing'),
  briefing_post_close: msg('Evening briefing'),
};

/** The action that places orders. */
export const TRADING_RUN_ACTION = 'tick';

/**
 * A default job's own words, else "Trading run" for a tick job or the
 * action's label, else the job name humanized. Never an id.
 */
export function jobLabel(job: Pick<ScheduledJobView, 'action' | 'name'>): string {
  const known = JOB_NAME_LABELS[job.name] ?? JOB_LABELS[job.action];
  return known ? t(known) : humanize(job.name);
}

/**
 * The job that fires next, from `GET /api/schedule`. `only` keeps jobs of
 * one action (the strip passes the trading run). A job due up to a minute
 * ago still counts, so "now" shows while it starts.
 */
export function nextJob(
  jobs: readonly ScheduledJobView[],
  now: number,
  only?: string,
): ScheduledJobView | null {
  let best: ScheduledJobView | null = null;
  let bestAt = Infinity;
  for (const j of jobs) {
    if (only && j.action !== only) continue;
    const at = j.next_run_at ? Date.parse(j.next_run_at) : NaN;
    if (Number.isFinite(at) && at >= now - 60_000 && at < bestAt) {
      best = j;
      bestAt = at;
    }
  }
  return best;
}

/** The next trading run (the `tick` action), or null when none is scheduled. */
export function nextTradingRun(
  jobs: readonly ScheduledJobView[],
  now: number,
): ScheduledJobView | null {
  return nextJob(jobs, now, TRADING_RUN_ACTION);
}
