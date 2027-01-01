import { msg, t } from '../../core/i18n/translate';

/**
 * The part of Stonks a log line comes from, by the first word of its code
 * (`options.rate_curve.flat_fallback` is Options). Codes with no entry use
 * their own first word.
 */
const PARTS: Readonly<Record<string, string>> = {
  account: msg('Accounts'),
  algo_slices: msg('Order slicing'),
  alpaca: 'Alpaca',
  api: msg('Console and API'),
  app: 'Stonks',
  assistant: msg('Assistant'),
  assistant_chat: msg('Assistant'),
  auth: msg('Sign-in'),
  backfill: msg('Data download'),
  backfill_job: msg('Data download'),
  backtest: msg('Backtests'),
  backup: msg('Backup'),
  bars: msg('Prices'),
  broker: msg('Broker'),
  broker_health: msg('Broker gateway check'),
  calendars: msg('Calendars'),
  connections: msg('Broker connections'),
  deploys: msg('Updates'),
  drain: msg('Restart'),
  engine: msg('Intraday engine'),
  engine_host: msg('Intraday engine'),
  ensure: msg('Missing data'),
  eodhd: 'EODHD',
  etoro: 'eToro',
  factor: msg('Factors'),
  forecast: msg('Forecasts'),
  halt: msg('Trading stops'),
  health: msg('Health check'),
  ibkr: 'Interactive Brokers',
  ingest: msg('Data updates'),
  intraday: msg('Intraday engine'),
  job: msg('Background jobs'),
  jobs: msg('Background jobs'),
  kill_switch: msg('Stop trading'),
  lab: msg('Lab'),
  lab_worker: msg('Lab worker'),
  lake: msg('Data store'),
  lifecycle: msg('Model retraining'),
  live: msg('Live trading'),
  manual_order: msg('Your own orders'),
  notify: msg('Notifications'),
  options: msg('Options'),
  order_draft: msg('Order drafts'),
  order_drafts: msg('Order drafts'),
  portfolio: msg('Portfolios'),
  price_alerts: msg('Price alerts'),
  reconcile: msg('Broker check'),
  research: msg('Research'),
  restore: msg('Restore'),
  risk: msg('Risk rules'),
  run: msg('Trading run'),
  schedule: msg('Schedule'),
  scheduler: msg('Scheduler'),
  screen_alerts: msg('Screen alerts'),
  screener: msg('Screener'),
  serve: 'Stonks',
  signup: msg('Sign-up'),
  state: msg('Settings and accounts store'),
  stops: msg('Protective stops'),
  strategy: msg('Strategies'),
  stream: msg('Price stream'),
  studio: msg('Strategy Studio'),
  submit: msg('Sending orders'),
  telegram: 'Telegram',
  tick: msg('Trading run'),
  universe: msg('Universes'),
  yahoo: 'Yahoo Finance',
};

/** Whole sentences for the lines a healthy or a fresh install writes most. */
const SENTENCES: Readonly<Record<string, string>> = {
  'options.rate_curve.flat_fallback': msg(
    'Options: no recent interest rates for this date, so one fixed rate was used.',
  ),
  notify: msg('Stonks wrote an alert for the admins. Open the line to read it.'),
  'lab.preflight.warning': msg(
    'Lab: a check before the test found something to know. Open the line to read it.',
  ),
  'research.queued': msg('A research task joined the queue.'),
  'scheduler.none': msg('No scheduler runs, so planned jobs do not start.'),
  'tick.auto_paused': msg(
    'Trading run: automatic trading was paused for a portfolio after a failure.',
  ),
  'tick.portfolio_failed': msg('Trading run: one portfolio failed. The others carried on.'),
  'tick.data_stale': msg('Trading run: the prices are too old to trade on.'),
  'tick.broker_outage': msg('Trading run: the broker did not answer.'),
  'state.slow_query': msg('A read of settings and accounts was slow.'),
  'scheduler.api_error': msg('Scheduler: the app answered with an error.'),
  'scheduler.already_claimed': msg('Scheduler: another process already runs this job.'),
  'state.lock_held': msg('A write to settings and accounts took longer than usual.'),
  'state.lock_timeout': msg('A write to settings and accounts waited too long and stopped.'),
  'app.context.lake_unavailable': msg('The data store cannot be read right now.'),
  'app.context.lake_back': msg('The data store can be read again.'),
  'crash_watch.unclean_stop': msg('Stonks stopped without a clean shutdown last time.'),
  'api.ready': msg('The console and the API are ready.'),
  'jobs.lane_wait_timeout': msg('A write waited too long for its turn and was not made.'),
  'telegram.started': msg('Telegram: the bot is listening.'),
  'telegram.not_started': msg('Telegram: the bot is not set up, so it did not start.'),
};

/** `flat_fallback` reads "flat fallback"; the first word may start a sentence. */
function plain(code: string): string {
  return code.replace(/[._]+/g, ' ').trim();
}

/** What happened, in words. The code itself stays in the opened line. */
export function logTitle(event: string): string {
  const sentence = SENTENCES[event];
  if (sentence) return t(sentence);
  // Lines from other libraries are sentences already.
  if (/\s/.test(event.trim()) || !event.trim()) return event;
  const dot = event.indexOf('.');
  const head = dot > 0 ? event.slice(0, dot) : '';
  const part = PARTS[head];
  const rest = plain(part ? event.slice(dot + 1) : event);
  if (part) return t('{part}: {what}', { part: t(part), what: rest });
  return rest.charAt(0).toUpperCase() + rest.slice(1);
}
