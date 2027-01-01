import type { DegradedBlockView, HealthCheckView, HealthConfig } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import { CHECK_WORDS, type CheckOutcome } from '../../core/schedule/run-status';
import { humanize } from '../../shared/ui/param-form/param-spec';
import type { CheckState } from '../../shared/check-status';
import type { PillTone } from '../../shared/ui/status-pill';

/**
 * Three states for the trader:
 * - good: the check passes;
 * - warning: needs a look soon (data a little stale, a recent ingest failure);
 * - critical: act now (no data, data far past its limit, a stuck run, a check
 *   that could not even run).
 */
export type HealthLevel = 'good' | 'warning' | 'critical';

const RANK: Record<HealthLevel, number> = { good: 0, warning: 1, critical: 2 };

export const LEVEL_TONE: Record<HealthLevel, PillTone> = {
  good: 'positive',
  warning: 'warn',
  critical: 'negative',
};

/** The pill on one check: the vocabulary's check words, the tone tells how urgent. */
export const LEVEL_LABEL: Record<HealthLevel, string> = {
  good: CHECK_WORDS.passed,
  warning: CHECK_WORDS.failed,
  critical: CHECK_WORDS.failed,
};

/** How urgent the overall state is, beside the count of failed checks. */
export const LEVEL_URGENCY: Record<HealthLevel, string> = {
  good: msg('All good'),
  warning: msg('Needs a look soon'),
  critical: msg('Act now'),
};

const FRESHNESS_PREFIX = 'freshness:';
/** A coin a real-money portfolio holds: fresh on weekends too (REQ-LEAD-COIN-4). */
const COIN_FRESHNESS_PREFIX = 'coin_freshness:';
const isFreshness = (name: string) =>
  name.startsWith(FRESHNESS_PREFIX) || name.startsWith(COIN_FRESHNESS_PREFIX);
/** A scheduled data job's last success (REQ-DATA-FRESH-9). */
const DATA_JOB_PREFIX = 'data_job:';
/** One check per broker gateway; the broker gateways panel shows them. */
const BROKER_PREFIX = 'broker:';
/** "latest bar 2026-09-19 (7d old, max 4d)" */
const AGE_RE = /\((\d+)d old, max (\d+)d\)/;
/** "latest bar 2026-09-21 (3 sessions missed, max 0)" */
const MISSED_RE = /\((\d+) sessions? missed, max (\d+)\)/;
/** This many sessions past the limit and nobody should wait for the next update. */
const CRITICAL_MISSED = 5;

/** What the server says for a ticker on a fresh install (REQ-OPS-HLT-17). */
const NO_DATA_YET = 'no data yet';

/** A fresh install's freshness check: nothing failed, the first data update is still to come. */
export function isNoDataYet(check: HealthCheckView): boolean {
  return (
    !check.ok &&
    !!check.warning &&
    check.name.startsWith(FRESHNESS_PREFIX) &&
    check.detail.startsWith(NO_DATA_YET)
  );
}

export function checkLevel(check: HealthCheckView): HealthLevel {
  if (check.ok || isNoDataYet(check)) return 'good';
  if (check.detail.startsWith('check error')) return 'critical';
  if (isFreshness(check.name)) {
    const missed = MISSED_RE.exec(check.detail);
    if (missed) {
      return Number(missed[1]) - Number(missed[2]) > CRITICAL_MISSED ? 'critical' : 'warning';
    }
    const m = AGE_RE.exec(check.detail);
    if (!m) return 'critical';
    const [age, max] = [Number(m[1]), Number(m[2])];
    return age > 2 * Math.max(max, 1) ? 'critical' : 'warning';
  }
  if (check.warning || check.name === 'ingest_failures') return 'warning';
  if (check.name.startsWith(DATA_JOB_PREFIX)) return 'warning';
  return 'critical';
}

/** Lab workers while none are in use: nothing to say, so the list leaves it out. */
function idle(check: HealthCheckView): boolean {
  if (check.name !== 'lab_queue' || !check.ok) return false;
  return (
    check.detail === 'no lab queue table' ||
    /^0 queued, 0 running, 0 workers? alive$/.test(check.detail)
  );
}

export function worstLevel(levels: Iterable<HealthLevel>): HealthLevel {
  let worst: HealthLevel = 'good';
  for (const level of levels) if (RANK[level] > RANK[worst]) worst = level;
  return worst;
}

export function overallLevel(checks: readonly HealthCheckView[]): HealthLevel {
  return worstLevel(checks.map(checkLevel));
}

export interface FreshnessRow {
  ticker: string;
  level: HealthLevel;
  detail: string;
  /** A fresh install: no price stored yet (REQ-OPS-HLT-17). */
  noData: boolean;
}

export interface LeveledCheck extends HealthCheckView {
  level: HealthLevel;
}

/**
 * Per-ticker freshness rows (worst first, then by ticker) and the remaining
 * checks (stuck runs, failures, crashed checks) sorted by name. Broker
 * gateway checks still count toward the overall level, but show in their
 * own panel.
 */
export function splitChecks(checks: readonly HealthCheckView[]): {
  freshness: FreshnessRow[];
  other: LeveledCheck[];
} {
  const freshness: FreshnessRow[] = [];
  const other: LeveledCheck[] = [];
  for (const c of checks) {
    const level = checkLevel(c);
    if (c.name.startsWith(FRESHNESS_PREFIX)) {
      freshness.push({
        ticker: c.name.slice(FRESHNESS_PREFIX.length),
        level,
        detail: plainDetail(c),
        noData: isNoDataYet(c),
      });
    } else if (!c.name.startsWith(BROKER_PREFIX) && !idle(c)) {
      other.push({ ...c, level });
    }
  }
  freshness.sort((a, b) => RANK[b.level] - RANK[a.level] || a.ticker.localeCompare(b.ticker));
  // Failing checks first, then by the name people read.
  other.sort(
    (a, b) => RANK[b.level] - RANK[a.level] || checkTitle(a.name).localeCompare(checkTitle(b.name)),
  );
  return { freshness, other };
}

/** How many checks of the report each part of the page shows. */
export interface CheckGroups {
  /** The System checks list. */
  system: number;
  /** One per ticker, in Data freshness. */
  freshness: number;
  /** One per broker gateway, in the broker gateways panel. */
  broker: number;
  /** Passing checks with nothing to report, left out of every list. */
  hidden: number;
}

/** Splits the report's checks the way `splitChecks` lays them out, so counts add up. */
export function checkGroups(checks: readonly HealthCheckView[]): CheckGroups {
  const groups: CheckGroups = { system: 0, freshness: 0, broker: 0, hidden: 0 };
  for (const c of checks) {
    if (c.name.startsWith(FRESHNESS_PREFIX)) groups.freshness++;
    else if (c.name.startsWith(BROKER_PREFIX)) groups.broker++;
    else if (idle(c)) groups.hidden++;
    else groups.system++;
  }
  return groups;
}

/**
 * Where the counted checks live on the page, in words, e.g.
 * "6 system checks and 5 tickers in Data freshness." The parts add up to the
 * headline's total; `null` when every check is a system check.
 */
export function checkGroupsText(g: CheckGroups): string | null {
  if (!g.freshness && !g.broker && !g.hidden) return null;
  const pick = (n: number, one: string, many: string) => t(n === 1 ? one : many, { n });
  const parts: string[] = [];
  if (g.system) parts.push(pick(g.system, msg('{n} system check'), msg('{n} system checks')));
  if (g.freshness) {
    parts.push(
      pick(g.freshness, msg('{n} ticker in Data freshness'), msg('{n} tickers in Data freshness')),
    );
  }
  if (g.broker) {
    parts.push(
      pick(
        g.broker,
        msg('{n} broker gateway in Broker gateways'),
        msg('{n} broker gateways in Broker gateways'),
      ),
    );
  }
  if (g.hidden) {
    parts.push(pick(g.hidden, msg('{n} idle check not listed'), msg('{n} idle checks not listed')));
  }
  const last = parts.pop()!;
  const list = parts.length ? t('{list} and {last}', { list: parts.join(', '), last }) : last;
  return t('Counted: {list}.', { list });
}

/**
 * The limit a check compares against, in words, from the report's
 * `[production.health]` thresholds; `null` when the API did not send it.
 */
export function checkThreshold(name: string, cfg: HealthConfig | null | undefined): string | null {
  if (!cfg) return null;
  const n = (v: number | undefined, unit: string) => (v == null ? null : `${v} ${t(unit)}`);
  switch (name) {
    case 'stuck_ticks': {
      const v = n(cfg.stuck_tick_minutes, 'min');
      return v && t('Stuck when running over {limit}', { limit: v });
    }
    case 'stuck_ingest_runs': {
      const v = n(cfg.stuck_ingest_minutes, 'min');
      return v && t('Stuck after {limit} with no progress', { limit: v });
    }
    case 'ingest_failures': {
      const v = n(cfg.ingest_failure_lookback_hours, 'h');
      return v && t('Failures in the last {limit}', { limit: v });
    }
    case 'notification_backlog':
    case 'notification_worker': {
      const v = n(cfg.delivery_waiting_minutes, 'min');
      return v && t('Late after {limit}', { limit: v });
    }
    case 'notification_stalled': {
      const v = n(cfg.delivery_stalled_minutes, 'min');
      return v && t('Stalled after {limit} with nothing sent', { limit: v });
    }
    case 'freshness': {
      // Sessions of each ticker's own exchange (REQ-DATA-FRESH-4).
      const missed = cfg.max_missed_sessions;
      if (missed == null) return null;
      if (missed === 0) return t('No trading day missing');
      return missed === 1
        ? t('At most 1 trading day missing')
        : t('At most {n} trading days missing', { n: missed });
    }
    case 'coin_freshness': {
      const days = cfg.max_coin_bar_age_days;
      if (days == null) return null;
      return days === 1
        ? t('Latest price at most {n} day old', { n: days })
        : t('Latest price at most {n} days old', { n: days });
    }
    default:
      return isFreshness(name) ? checkThreshold(name.split(':')[0], cfg) : null;
  }
}

/** A check's name and one line on what it watches, for people. */
export interface CheckInfo {
  title: string;
  meaning: string;
}

/**
 * Every check the server runs, by its id. The Health page and the Dashboard
 * show these, never the id ("lab_queue"). A new server check needs an entry
 * here; until then its id is written out in words.
 */
export const CHECKS: Readonly<Record<string, CheckInfo>> = {
  freshness: {
    title: msg('Price data is up to date'),
    meaning: msg(
      'Each traded ticker has a recent daily price, so trading runs decide on current data.',
    ),
  },
  coin_freshness: {
    title: msg('Coin prices are up to date'),
    meaning: msg(
      'Each coin held with real money has a recent daily price. Coins trade every day, so this counts weekends too.',
    ),
  },
  stuck_ticks: {
    title: msg('Stuck trading runs'),
    meaning: msg('A trading run that runs far longer than usual has probably hung.'),
  },
  stuck_ingest_runs: {
    title: msg('Stuck data updates'),
    meaning: msg(
      'A data update that stopped making progress has probably hung. One cut off by a restart shows as Interrupted instead.',
    ),
  },
  ingest_failures: {
    title: msg('Recent data update failures'),
    meaning: msg('Data updates that ended in an error lately.'),
  },
  fx_rates: {
    title: msg('Exchange rates'),
    meaning: msg(
      'Every portfolio has a fresh exchange rate for each currency it holds. Without one, values in its base currency are old or left out.',
    ),
  },
  var_violations: {
    title: msg('Risk estimate accuracy'),
    meaning: msg(
      'Counts the days a portfolio lost more than its daily risk estimate. Far too many or too few means the estimate is off.',
    ),
  },
  lab_queue: {
    title: msg('Lab workers'),
    meaning: msg('Lab jobs sent to separate workers get picked up and finish.'),
  },
  lake_open: {
    title: msg('Market data file'),
    meaning: msg(
      'The file that holds the market data can be opened. While it cannot, the app runs without prices and no trading run buys.',
    ),
  },
  backfill_stalled: {
    title: msg('Backfill is moving'),
    meaning: msg(
      'A running backfill keeps storing data. One that stores nothing for a long time has probably hung.',
    ),
  },
  data_job: {
    title: msg('Scheduled data update'),
    meaning: msg('How long ago this scheduled update last worked.'),
  },
  risk_halts: {
    title: msg('Trading stops'),
    meaning: msg(
      'Whether a stop on trading is in force: Stop trading, a loss limit or a data problem.',
    ),
  },
  scheduler_heartbeat: {
    title: msg('Scheduler heartbeat'),
    meaning: msg(
      'The scheduler reports every minute. A long silence means it died and no job runs.',
    ),
  },
  missed_fires: {
    title: msg('Late scheduled runs'),
    meaning: msg(
      'Scheduled runs start on time. A late one usually means the computer slept or the app was down.',
    ),
  },
  outside_watch: {
    title: msg('Outside check'),
    meaning: msg(
      'Another service watches this computer from outside and tells you when it goes silent. Without it nobody notices when the computer is off.',
    ),
  },
  access_rates: {
    title: msg('Sign-ups and failed sign-ins'),
    meaning: msg(
      'Counts new accounts and failed sign-ins in the last 24 hours. Many failures can mean someone is guessing passwords.',
    ),
  },
  vendor_budget: {
    title: msg('Data calls left today'),
    meaning: msg(
      'Calls to the data vendor left today. At zero, data updates wait for midnight UTC.',
    ),
  },
  deputy: {
    title: msg('Someone else can stop trading'),
    meaning: msg(
      'While a portfolio trades real money, a deputy is named on the People page and has signed in lately, so trading can be stopped when you are away.',
    ),
  },
  deputy_practice: {
    title: msg('Practice stop'),
    meaning: msg(
      'While a portfolio trades real money, the deputy practises once a year on a paper portfolio. Ask for it on Schedule and backups.',
    ),
  },
  key_locations: {
    title: msg('Where the keys are kept'),
    meaning: msg(
      'Someone else must be able to find the keys a restore needs. Stonks asks once a year if the recorded places are still true.',
    ),
  },
  deploys: {
    title: msg('Automatic updates'),
    meaning: msg(
      'Whether automatic updates of the app work: none failed, waited too long or went silent.',
    ),
  },
  signup_email: {
    title: msg('Sign-up email'),
    meaning: msg(
      'Whether this server can send the email that confirms a new account. When sign-up is open and it cannot, new accounts wait for an admin.',
    ),
  },
  signup_waiting: {
    title: msg('Accounts waiting'),
    meaning: msg('New accounts that have waited more than two days for an admin to approve them.'),
  },
  offsite_immutable: {
    title: msg('Locked off-site copy'),
    meaning: msg(
      'Whether the copy in the cloud is locked, so nobody can delete it before its time, not even with the key the app uses.',
    ),
  },
  mail_domain: {
    title: msg('Mail address setup'),
    meaning: msg(
      'Whether the domain that account emails come from is set up so mail providers trust it (SPF, DKIM and DMARC).',
    ),
  },
  power: {
    title: msg('Power'),
    meaning: msg(
      'Whether the computer runs on mains power, and has a battery or UPS for a power cut.',
    ),
  },
  disk_encryption: {
    title: msg('Disk encryption'),
    meaning: msg(
      'Whether the disks that hold your data are encrypted, so nobody can read them without your key.',
    ),
  },
  notification_backlog: {
    title: msg('Notifications waiting'),
    meaning: msg('Alerts go out within minutes. A backlog means a channel or the sender is stuck.'),
  },
  notification_worker: {
    title: msg('Notification sender'),
    meaning: msg('Something is running that sends alerts to push, email, Telegram and webhooks.'),
  },
  notification_stalled: {
    title: msg('Notifications stalled'),
    meaning: msg(
      'Whether alerts still go out. When none went out for a while and some wait, every admin is told.',
    ),
  },
  clock: {
    title: msg('Server clock'),
    meaning: msg(
      'The server clock matches a time server within 2 seconds, so scheduled runs start on time.',
    ),
  },
  notification_dead: {
    title: msg('Notifications given up'),
    meaning: msg('Alerts that could not be delivered in the last 24 hours, by channel.'),
  },
  notification_channel_push: {
    title: msg('Push notifications'),
    meaning: msg('Whether this server can send alerts to browsers and installed apps.'),
  },
  notification_channel_email: {
    title: msg('Alert email'),
    meaning: msg('Whether this server can send alerts by email.'),
  },
  notification_channel_telegram: {
    title: msg('Telegram'),
    meaning: msg('Whether this server can send alerts to Telegram, and Telegram accepts its bot.'),
  },
  notification_push_old_key: {
    title: msg('Devices on an old push key'),
    meaning: msg(
      'Devices that signed up for push before the server key changed. Each moves to the new key the next time it opens Stonks.',
    ),
  },
};

/** Human names for the run checks (kept for older callers). */
export const CHECK_TITLES: Record<string, string> = Object.fromEntries(
  Object.entries(CHECKS).map(([id, info]) => [id, info.title]),
);

/** "Stuck trading runs", "Freshness of AAPL.US"; never the raw id. */
export function checkTitle(name: string): string {
  if (CHECKS[name]) return t(CHECKS[name].title);
  if (isFreshness(name)) {
    return t('Freshness of {ticker}', { ticker: name.slice(name.indexOf(':') + 1) });
  }
  if (name.startsWith(BROKER_PREFIX)) {
    return t('Broker gateway {name}', { name: name.slice(BROKER_PREFIX.length) });
  }
  if (name.startsWith(DATA_JOB_PREFIX)) {
    return t('Scheduled update: {job}', {
      job: humanize(name.slice(DATA_JOB_PREFIX.length)).toLowerCase(),
    });
  }
  return humanize(name.replace(/:+/g, ' '));
}

/** Where an admin acts on a failing check. */
export const CHECK_ACTIONS: Readonly<Record<string, { label: string; link: string }>> = {
  stuck_ticks: { label: msg('Open trading runs'), link: '/orders/ticks' },
  stuck_ingest_runs: { label: msg('Open data updates'), link: '/data' },
  ingest_failures: { label: msg('Open data updates'), link: '/data' },
  fx_rates: { label: msg('Open data updates'), link: '/data' },
  backfill_stalled: { label: msg('Open the backfill'), link: '/data/backfill' },
  var_violations: { label: msg('Open risk'), link: '/insights/risk' },
  lab_queue: { label: msg('Open the lab'), link: '/lab' },
  risk_halts: { label: msg('Open halts'), link: '/ops/halts' },
  key_locations: { label: msg('Open backups'), link: '/ops/schedule' },
};

/** One line on what the check watches, or null for a check we do not know. */
export function checkMeaning(name: string): string | null {
  const base = isFreshness(name)
    ? name.split(':')[0]
    : name.startsWith(DATA_JOB_PREFIX)
      ? 'data_job'
      : name;
  const meaning = CHECKS[base]?.meaning;
  return meaning ? t(meaning) : null;
}

/** What the server says about a check that has never run (the price check). */
const NOT_RUN = 'not run yet';

/** What the server says when a check passes only for lack of data. */
const NO_DATA_DETAILS = new Set(['not enough days yet']);

/** Passed, failed, or passed for lack of data ("Not enough data yet"). */
export function checkOutcome(check: HealthCheckView): CheckOutcome {
  if (!check.ok) return 'failed';
  return NO_DATA_DETAILS.has(check.detail) ? 'no_data' : 'passed';
}

/**
 * The check on the one status model (F4): a check that passes for lack of
 * data or has never run counts as not run, never as passed.
 */
export function checkState(check: HealthCheckView): CheckState {
  if (isNoDataYet(check)) return 'not_run';
  if (!check.ok) return 'failed';
  if (check.detail === NOT_RUN || checkOutcome(check) === 'no_data') return 'not_run';
  return 'passed';
}

/** The pill for one check: its word and tone. */
export function checkPill(check: HealthCheckView): { label: string; tone: PillTone } {
  if (isNoDataYet(check)) return { label: t('No data yet'), tone: 'neutral' };
  if (check.ok && check.detail === NOT_RUN) return { label: t('Not run yet'), tone: 'neutral' };
  if (checkOutcome(check) === 'no_data') return { label: CHECK_WORDS.no_data, tone: 'neutral' };
  const level = checkLevel(check);
  return { label: LEVEL_LABEL[level], tone: LEVEL_TONE[level] };
}

/** One of two catalogue sentences by count, `{n}` filled in. */
const plural = (n: number, one: string, many: string, values: Record<string, unknown> = {}) =>
  t(n === 1 ? one : many, { n, ...values });
const listCount = (text: string) => text.split(',').filter((s) => s.trim()).length;

/**
 * The server's detail in plain words: "None." for "none", counts instead of
 * run ids, "Latest price 2026-09-25, 3 days old." for a freshness row. An
 * unknown detail shows as it came, with a capital letter.
 */
export function plainDetail(check: HealthCheckView): string {
  const d = check.detail.trim();
  if (d === '' || d === 'none') return t('None.');
  if (d.startsWith('check error')) {
    const reason = d.replace(/^check error:?\s*/, '') || t('no reason given');
    return t('The check could not run: {why}.', { why: reason });
  }
  let m: RegExpExecArray | null;
  if (isFreshness(check.name) || check.name === 'freshness') {
    if (d === 'no daily bars') return t('No daily prices stored yet.');
    if (d.startsWith('a stored price file is damaged')) {
      return t('A stored price file is damaged. The next daily update fetches the prices again.');
    }
    if (d.startsWith(NO_DATA_YET)) return t('No data yet. Next step: run the first data update.');
    if ((m = /^latest bar (\S+) \((\d+) sessions? missed/.exec(d))) {
      const n = Number(m[2]);
      if (n === 0) return t('Latest price {date}, no trading day missing.', { date: m[1] });
      return plural(
        n,
        msg('Latest price {date}, {n} trading day missing.'),
        msg('Latest price {date}, {n} trading days missing.'),
        { date: m[1] },
      );
    }
    if ((m = /^latest bar (\S+) \((\d+)d old/.exec(d))) {
      return plural(
        Number(m[2]),
        msg('Latest price {date}, {n} day old.'),
        msg('Latest price {date}, {n} days old.'),
        {
          date: m[1],
        },
      );
    }
  }
  if (check.name.startsWith(DATA_JOB_PREFIX)) {
    if ((m = /^last success (\S+ \S+) UTC \((\d+[mhd]) old/.exec(d))) {
      return d.endsWith('the newest run failed')
        ? t('Last worked {age} ago, and the newest run failed.', { age: m[2] })
        : t('Last worked {age} ago.', { age: m[2] });
    }
    if (d === 'never succeeded') return t('It has never worked here.');
    if (d === 'nothing to do here so far') return t('Nothing to do here so far.');
  }
  switch (check.name) {
    case 'backfill_stalled':
      if (d === 'not running') return t('The backfill is not running.');
      if (d === 'moving') return t('The backfill is storing data.');
      if ((m = /^running, but nothing was stored for (\d+) min/.exec(d))) {
        return t('Running, but nothing was stored for {n} minutes.', { n: m[1] });
      }
      break;
    case 'lake_open':
      if (d === 'open') return t('The file is open.');
      break;
    case 'disk_encryption':
      return check.ok
        ? t('The disks that hold your data are encrypted.')
        : t(
            'A disk that holds your data is not encrypted, or its encryption is paused. Turn on BitLocker or device encryption in the Windows settings.',
          );
    case 'clock':
      if ((m = /^(\S+) s ahead of the time server/.exec(d))) {
        return t('Ahead of the time server by {n} s.', { n: m[1] });
      }
      if ((m = /^(\S+) s behind the time server/.exec(d))) {
        return t('Behind the time server by {n} s.', { n: m[1] });
      }
      if (d.startsWith('not checked')) return t('Not checked: the time server did not answer.');
      break;
    case 'stuck_ticks':
      if ((m = /^running > (\d+)m: (.*)$/.exec(d))) {
        return plural(
          listCount(m[2]),
          msg('{n} trading run running over {min} minutes.'),
          msg('{n} trading runs running over {min} minutes.'),
          { min: m[1] },
        );
      }
      break;
    case 'stuck_ingest_runs':
      if ((m = /^no progress for > (\d+)m: (.*)$/.exec(d))) {
        return plural(
          listCount(m[2]),
          msg('{n} data update made no progress for over {min} minutes.'),
          msg('{n} data updates made no progress for over {min} minutes.'),
          { min: m[1] },
        );
      }
      if ((m = /^running > (\d+)m: (.*)$/.exec(d))) {
        return plural(
          listCount(m[2]),
          msg('{n} data update running over {min} minutes.'),
          msg('{n} data updates running over {min} minutes.'),
          { min: m[1] },
        );
      }
      break;
    case 'ingest_failures':
      if ((m = /^failed in last (\d+)h: (.*)$/.exec(d))) {
        return plural(
          listCount(m[2]),
          msg('{n} data update failed in the last {h} hours.'),
          msg('{n} data updates failed in the last {h} hours.'),
          { h: m[1] },
        );
      }
      break;
    case 'fx_rates':
      if (d === 'no exchange rate needed') return t('No portfolio needs an exchange rate.');
      if (/^\d+ pairs? up to date$/.test(d)) return t('Every exchange rate needed is fresh.');
      if ((m = /^no fresh exchange rate for (.*)$/.exec(d)))
        return t('No fresh exchange rate for: {list}.', { list: m[1] });
      break;
    case 'var_violations':
      if (d === 'not enough days yet') return t('Too few trading days scored to judge yet.');
      if (d === 'within band' || d === 'within band or too few days') {
        return t('Within the expected range.');
      }
      if (d === 'no risk_snapshots table') return t('No risk estimates recorded yet.');
      if ((m = /^outside [^:]+: (.*)$/.exec(d))) {
        return plural(
          listCount(m[1]),
          msg('{n} portfolio outside the expected range.'),
          msg('{n} portfolios outside the expected range.'),
        );
      }
      break;
    case 'lab_queue': {
      if (d === 'no lab queue table') return t('Lab workers are not in use.');
      const q = /(\d+) queued, (\d+) running, (\d+) workers? alive/.exec(d);
      const summary = q
        ? plural(
            Number(q[3]),
            msg('{waiting} waiting, {running} running, {n} worker up.'),
            msg('{waiting} waiting, {running} running, {n} workers up.'),
            { waiting: q[1], running: q[2] },
          )
        : '';
      if ((m = /^(\d+) running jobs? without a worker/.exec(d))) {
        const lost = plural(
          Number(m[1]),
          msg('{n} running job lost the worker.'),
          msg('{n} running jobs lost the worker.'),
        );
        return `${lost} ${summary}`.trim();
      }
      if ((m = /^oldest job waited (\d+) min with no live worker/.exec(d))) {
        const waited = t('A job waited {min} minutes with no worker running.', { min: m[1] });
        return `${waited} ${summary}`.trim();
      }
      if (summary) return summary;
      break;
    }
    case 'notification_backlog':
      if ((m = /^(\d+) notifications? waiting over (\d+) min$/.exec(d))) {
        if (Number(m[1]) === 0) return t('None.');
        return plural(
          Number(m[1]),
          msg('{n} notification waiting over {min} minutes.'),
          msg('{n} notifications waiting over {min} minutes.'),
          { min: m[2] },
        );
      }
      break;
    case 'notification_worker':
      if (d === 'a delivery worker is sending') return t('Running.');
      if (d === 'no delivery worker has run here yet') return t('It has not run here yet.');
      if ((m = /^a delivery worker last ran at (.*)$/.exec(d))) {
        return t('It last ran at {when}.', { when: m[1] });
      }
      break;
    case 'notification_channel_push':
    case 'notification_channel_email':
    case 'notification_channel_telegram':
      if (d === 'keys set' || d === 'mail server set' || d === 'bot token set') return t('Ready.');
      break;
    case 'notification_push_old_key':
      if (d === 'none') return t('None.');
      if ((m = /^(\d+) devices? on an old push key/.exec(d))) {
        return plural(
          Number(m[1]),
          msg('{n} device moves to the new key on its next visit.'),
          msg('{n} devices move to the new key on their next visit.'),
        );
      }
      break;
    case 'notification_stalled':
      if (d === 'deliveries go out') return t('Alerts go out.');
      if ((m = /^nothing delivered for (\d+) min while (\d+) notifications? waited$/.exec(d))) {
        return plural(
          Number(m[2]),
          msg('Nothing went out for {min} minutes while {n} notification waited.'),
          msg('Nothing went out for {min} minutes while {n} notifications waited.'),
          { min: m[1] },
        );
      }
      break;
    case 'notification_dead':
      if ((m = /^given up in the last 24 h: (.*)$/.exec(d))) {
        return m[1] === 'none' ? t('None.') : t('Given up: {channels}.', { channels: m[1] });
      }
      break;
    case 'risk_halts':
      if (d === 'no halt in force' || d === 'no risk_halts table') return t('No stop in force.');
      return plural(d.split(';').length, msg('{n} stop in force.'), msg('{n} stops in force.'));
  }
  return d.charAt(0).toUpperCase() + d.slice(1);
}

/** What the schedule says about the scheduler, as `GET /api/schedule` sends it. */
export interface SchedulerView {
  hosted: boolean;
  /** null: the server could not read the heartbeat (unknown, never "stopped"). */
  running?: boolean | null;
  jobs: readonly { action: string; next_run_at: string | null }[];
}

/** The scheduler check (F6): is a scheduler alive to fire the next trading run. */
export interface SchedulerCheck {
  state: CheckState;
  level: HealthLevel;
  /** The pill word. */
  label: string;
  /** What it found, in a sentence. */
  detail: string;
  /** The verdict headline when it fails: it outranks every other check. */
  headline: string | null;
}

export const SCHEDULER_CHECK: CheckInfo = {
  title: msg('Scheduler running'),
  meaning: msg('A scheduler is alive to start the trading run and the other jobs on time.'),
};

/**
 * The scheduler as a check. It fails when no scheduler runs: critical when a
 * trading run is scheduled (it will not fire), a warning when only other jobs
 * wait. Not run when the schedule could not be read or the server did not
 * say. `when` writes the next run's time ("Mon 22:45").
 */
export function schedulerCheck(
  view: SchedulerView | null,
  when: (iso: string) => string,
  now: number = Date.now(),
): SchedulerCheck {
  if (!view) {
    return {
      state: 'not_run',
      level: 'good',
      label: t('Not checked'),
      detail: t('Could not read the schedule. Reload the page to try again.'),
      headline: null,
    };
  }
  const next = view.jobs
    .filter((j) => j.action === 'tick' && j.next_run_at)
    .map((j) => j.next_run_at!)
    .filter((at) => Date.parse(at) >= now - 60_000)
    .sort()
    .at(0);
  const tick = view.jobs.some((j) => j.action === 'tick');
  if (view.hosted || view.running === true) {
    return {
      state: 'passed',
      level: 'good',
      label: t('Passed'),
      detail: next
        ? t('Running. The next trading run is at {when}.', { when: when(next) })
        : tick
          ? t('Running. No trading run is due soon.')
          : t('Running. No trading run is scheduled.'),
      headline: null,
    };
  }
  if (view.running !== false) {
    return {
      state: 'not_run',
      level: 'good',
      label: t('Not checked'),
      detail: t('The server did not say whether a scheduler runs.'),
      headline: null,
    };
  }
  if (!tick) {
    return {
      state: 'failed',
      level: 'warning',
      label: t('Stopped'),
      detail: t('No scheduler is running, so scheduled jobs do not start on their own.'),
      headline: t('Scheduler stopped: scheduled jobs will not start'),
    };
  }
  const run = next ? t('the {when} trading run', { when: when(next) }) : t('the trading run');
  return {
    state: 'failed',
    level: 'critical',
    label: t('Stopped'),
    detail: t('No scheduler is running, so {run} will not fire. Trading runs only start by hand.', {
      run,
    }),
    headline: t('Scheduler stopped: {run} will not fire', { run }),
  };
}

/** Weekdays (Monday to Friday) after `from` up to and including `to`. */
export function weekdaysBetween(from: Date, to: Date): number {
  const day = 86_400_000;
  const start = Date.UTC(from.getUTCFullYear(), from.getUTCMonth(), from.getUTCDate());
  const end = Date.UTC(to.getUTCFullYear(), to.getUTCMonth(), to.getUTCDate());
  let n = 0;
  for (let t = start + day; t <= end; t += day) {
    const wd = new Date(t).getUTCDay();
    if (wd !== 0 && wd !== 6) n++;
  }
  return n;
}

/**
 * The age of the last trading run in words (F39): "9 Nov 2026, 26 days ago".
 * `late` when more than one trading day went by without a run, so the page
 * can warn instead of claiming freshness.
 */
export function lastRunAge(
  run: { as_of?: string | null; started_at: string } | null,
  formatDay: (iso: string) => string,
  now: Date = new Date(),
): { text: string; late: boolean } {
  if (!run) return { text: t('No trading run yet'), late: false };
  const at = new Date(run.started_at);
  if (Number.isNaN(at.getTime())) return { text: formatDay(run.started_at), late: false };
  const days = Math.floor((now.getTime() - at.getTime()) / 86_400_000);
  const ago = days <= 0 ? t('today') : days === 1 ? t('1 day ago') : t('{n} days ago', { n: days });
  return {
    text: `${formatDay(run.as_of ?? run.started_at)}, ${ago}`,
    late: weekdaysBetween(at, now) > 1,
  };
}

// ---- degraded blocks (P49) --------------------------------------------------

type DegradedBlock = DegradedBlockView['block'];

const DEGRADED: Readonly<Record<DegradedBlock, { title: string; link: string | null }>> = {
  lake: { title: msg('Market data file'), link: null },
  backfill_status: { title: msg('Backfill status'), link: '/data/backfill' },
  state_queries: { title: msg('State database'), link: null },
  assistant_model: { title: msg('Assistant model'), link: '/assistant' },
  lab_job: { title: msg('Lab job'), link: '/lab' },
  backfill: { title: msg('Backfill'), link: '/data/backfill' },
  lab: { title: msg('Lab'), link: '/lab' },
  notifications: { title: msg('Notifications'), link: null },
  streaming: { title: msg('Intraday engine'), link: null },
};

/** A degraded block's name in plain words. */
export function degradedTitle(block: DegradedBlock): string {
  const title = DEGRADED[block]?.title;
  return title ? t(title) : humanize(block);
}

/** Where to look at a degraded block, when a page shows it. */
export function degradedLink(block: DegradedBlock): string | null {
  return DEGRADED[block]?.link ?? null;
}

/** A report older than this is marked stale (REQ-OPS-HLT-18). */
export const REPORT_STALE_MS = 10 * 60_000;

/**
 * Is the report on screen out of date: older than 10 minutes, or the server
 * could not be reached on the last try (REQ-OPS-HLT-18).
 */
export function reportAge(
  checkedAt: string | null,
  now: number,
  unreachable: boolean,
): { stale: boolean; reason: 'old' | 'unreachable' | null } {
  if (unreachable) return { stale: true, reason: 'unreachable' };
  if (checkedAt && now - Date.parse(checkedAt) > REPORT_STALE_MS) {
    return { stale: true, reason: 'old' };
  }
  return { stale: false, reason: null };
}
