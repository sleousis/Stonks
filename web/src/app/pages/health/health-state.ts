import type { DegradedBlockView, HealthCheckView, HealthConfig } from '../../api/models';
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
  good: 'All good',
  warning: 'Needs a look soon',
  critical: 'Act now',
};

const FRESHNESS_PREFIX = 'freshness:';
/** One check per broker gateway; the broker gateways panel shows them. */
const BROKER_PREFIX = 'broker:';
/** "latest bar 2026-09-19 (7d old, max 4d)" */
const AGE_RE = /\((\d+)d old, max (\d+)d\)/;

export function checkLevel(check: HealthCheckView): HealthLevel {
  if (check.ok) return 'good';
  if (check.detail.startsWith('check error')) return 'critical';
  if (check.name.startsWith(FRESHNESS_PREFIX)) {
    const m = AGE_RE.exec(check.detail);
    if (!m) return 'critical';
    const [age, max] = [Number(m[1]), Number(m[2])];
    return age > 2 * Math.max(max, 1) ? 'critical' : 'warning';
  }
  if (check.name === 'ingest_failures') return 'warning';
  return 'critical';
}

/** Lab workers while none are in use: nothing to say, so the list leaves it out. */
function idle(check: HealthCheckView): boolean {
  if (check.name !== 'lab_queue' || !check.ok) return false;
  return (
    check.detail === 'no lab queue table' ||
    /^0 queued, 0 running, 0 worker\(s\) alive$/.test(check.detail)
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
  const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
  const parts: string[] = [];
  if (g.system) parts.push(plural(g.system, 'system check', 'system checks'));
  if (g.freshness) parts.push(`${plural(g.freshness, 'ticker', 'tickers')} in Data freshness`);
  if (g.broker)
    parts.push(`${plural(g.broker, 'broker gateway', 'broker gateways')} in Broker gateways`);
  if (g.hidden) parts.push(plural(g.hidden, 'idle check not listed', 'idle checks not listed'));
  const last = parts.pop()!;
  return `Counted: ${parts.length ? `${parts.join(', ')} and ${last}` : last}.`;
}

/**
 * The limit a check compares against, in words, from the report's
 * `[production.health]` thresholds; `null` when the API did not send it.
 */
export function checkThreshold(name: string, t: HealthConfig | null | undefined): string | null {
  if (!t) return null;
  const n = (v: number | undefined, unit: string) => (v == null ? null : `${v} ${unit}`);
  switch (name) {
    case 'stuck_ticks': {
      const v = n(t.stuck_tick_minutes, 'min');
      return v && `Stuck when running over ${v}`;
    }
    case 'stuck_ingest_runs': {
      const v = n(t.stuck_ingest_minutes, 'min');
      return v && `Stuck after ${v} with no progress`;
    }
    case 'ingest_failures': {
      const v = n(t.ingest_failure_lookback_hours, 'h');
      return v && `Failures in the last ${v}`;
    }
    case 'freshness': {
      const days = t.max_bar_age_days;
      return days == null ? null : `Latest price at most ${days} day${days === 1 ? '' : 's'} old`;
    }
    default:
      return name.startsWith(FRESHNESS_PREFIX) ? checkThreshold('freshness', t) : null;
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
    title: 'Price data is up to date',
    meaning: 'Each traded ticker has a recent daily price, so trading runs decide on current data.',
  },
  stuck_ticks: {
    title: 'Stuck trading runs',
    meaning: 'A trading run that runs far longer than usual has probably hung.',
  },
  stuck_ingest_runs: {
    title: 'Stuck data updates',
    meaning:
      'A data update that stopped making progress has probably hung. One cut off by a restart shows as Interrupted instead.',
  },
  ingest_failures: {
    title: 'Recent data update failures',
    meaning: 'Data updates that ended in an error lately.',
  },
  var_violations: {
    title: 'Risk estimate accuracy',
    meaning:
      'Counts the days a portfolio lost more than its daily risk estimate. Far too many or too few means the estimate is off.',
  },
  lab_queue: {
    title: 'Lab workers',
    meaning: 'Lab jobs sent to separate workers get picked up and finish.',
  },
  risk_halts: {
    title: 'Trading stops',
    meaning: 'Whether a stop on trading is in force: Stop trading, a loss limit or a data problem.',
  },
};

/** Human names for the run checks (kept for older callers). */
export const CHECK_TITLES: Record<string, string> = Object.fromEntries(
  Object.entries(CHECKS).map(([id, info]) => [id, info.title]),
);

/** "Stuck trading runs", "Freshness of AAPL.US"; never the raw id. */
export function checkTitle(name: string): string {
  if (CHECKS[name]) return CHECKS[name].title;
  if (name.startsWith(FRESHNESS_PREFIX)) {
    return `Freshness of ${name.slice(FRESHNESS_PREFIX.length)}`;
  }
  if (name.startsWith(BROKER_PREFIX)) {
    return `Broker gateway ${name.slice(BROKER_PREFIX.length)}`;
  }
  return humanize(name.replace(/:+/g, ' '));
}

/** Where an admin acts on a failing check. */
export const CHECK_ACTIONS: Readonly<Record<string, { label: string; link: string }>> = {
  stuck_ticks: { label: 'Open trading runs', link: '/orders/ticks' },
  stuck_ingest_runs: { label: 'Open data updates', link: '/data' },
  ingest_failures: { label: 'Open data updates', link: '/data' },
  var_violations: { label: 'Open risk', link: '/insights/risk' },
  lab_queue: { label: 'Open the lab', link: '/lab' },
  risk_halts: { label: 'Open halts', link: '/ops/halts' },
};

/** One line on what the check watches, or null for a check we do not know. */
export function checkMeaning(name: string): string | null {
  const base = name.startsWith(FRESHNESS_PREFIX) ? 'freshness' : name;
  return CHECKS[base]?.meaning ?? null;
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
  if (!check.ok) return 'failed';
  if (check.detail === NOT_RUN || checkOutcome(check) === 'no_data') return 'not_run';
  return 'passed';
}

/** The pill for one check: its word and tone. */
export function checkPill(check: HealthCheckView): { label: string; tone: PillTone } {
  if (check.ok && check.detail === NOT_RUN) return { label: 'Not run yet', tone: 'neutral' };
  if (checkOutcome(check) === 'no_data') return { label: CHECK_WORDS.no_data, tone: 'neutral' };
  const level = checkLevel(check);
  return { label: LEVEL_LABEL[level], tone: LEVEL_TONE[level] };
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const listCount = (text: string) => text.split(',').filter((s) => s.trim()).length;

/**
 * The server's detail in plain words: "None." for "none", counts instead of
 * run ids, "Latest price 2026-09-25, 3 days old." for a freshness row. An
 * unknown detail shows as it came, with a capital letter.
 */
export function plainDetail(check: HealthCheckView): string {
  const d = check.detail.trim();
  if (d === '' || d === 'none') return 'None.';
  if (d.startsWith('check error')) {
    const reason = d.replace(/^check error:?\s*/, '') || 'no reason given';
    return `The check could not run: ${reason}.`;
  }
  let m: RegExpExecArray | null;
  if (check.name.startsWith(FRESHNESS_PREFIX) || check.name === 'freshness') {
    if (d === 'no daily bars') return 'No daily prices stored yet.';
    if ((m = /^latest bar (\S+) \((\d+)d old/.exec(d))) {
      return `Latest price ${m[1]}, ${plural(Number(m[2]), 'day')} old.`;
    }
  }
  switch (check.name) {
    case 'stuck_ticks':
      if ((m = /^running > (\d+)m: (.*)$/.exec(d))) {
        return `${plural(listCount(m[2]), 'trading run')} running over ${m[1]} minutes.`;
      }
      break;
    case 'stuck_ingest_runs':
      if ((m = /^no progress for > (\d+)m: (.*)$/.exec(d))) {
        return `${plural(listCount(m[2]), 'data update')} made no progress for over ${m[1]} minutes.`;
      }
      if ((m = /^running > (\d+)m: (.*)$/.exec(d))) {
        return `${plural(listCount(m[2]), 'data update')} running over ${m[1]} minutes.`;
      }
      break;
    case 'ingest_failures':
      if ((m = /^failed in last (\d+)h: (.*)$/.exec(d))) {
        return `${plural(listCount(m[2]), 'data update')} failed in the last ${m[1]} hours.`;
      }
      break;
    case 'var_violations':
      if (d === 'not enough days yet') return 'Too few trading days scored to judge yet.';
      if (d === 'within band' || d === 'within band or too few days') {
        return 'Within the expected range.';
      }
      if (d === 'no risk_snapshots table') return 'No risk estimates recorded yet.';
      if ((m = /^outside [^:]+: (.*)$/.exec(d))) {
        return `${plural(listCount(m[1]), 'portfolio')} outside the expected range.`;
      }
      break;
    case 'lab_queue': {
      if (d === 'no lab queue table') return 'Lab workers are not in use.';
      const q = /(\d+) queued, (\d+) running, (\d+) worker\(s\) alive/.exec(d);
      const summary = q
        ? `${q[1]} waiting, ${q[2]} running, ${plural(Number(q[3]), 'worker')} up.`
        : '';
      if ((m = /^(\d+) running job\(s\) lost their worker/.exec(d))) {
        return `${plural(Number(m[1]), 'running job')} lost the worker. ${summary}`.trim();
      }
      if ((m = /^oldest job waited (\d+) min with no live worker/.exec(d))) {
        return `A job waited ${m[1]} minutes with no worker running. ${summary}`.trim();
      }
      if (summary) return summary;
      break;
    }
    case 'risk_halts':
      if (d === 'no halt in force' || d === 'no risk_halts table') return 'No stop in force.';
      return `${plural(d.split(';').length, 'stop')} in force.`;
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
  title: 'Scheduler running',
  meaning: 'A scheduler is alive to start the trading run and the other jobs on time.',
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
      label: 'Not checked',
      detail: 'Could not read the schedule.',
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
      label: 'Passed',
      detail: next
        ? `Running. The next trading run is at ${when(next)}.`
        : tick
          ? 'Running. No trading run is due soon.'
          : 'Running. No trading run is scheduled.',
      headline: null,
    };
  }
  if (view.running !== false) {
    return {
      state: 'not_run',
      level: 'good',
      label: 'Not checked',
      detail: 'The server did not say whether a scheduler runs.',
      headline: null,
    };
  }
  if (!tick) {
    return {
      state: 'failed',
      level: 'warning',
      label: 'Stopped',
      detail: 'No scheduler is running, so scheduled jobs do not start on their own.',
      headline: 'Scheduler stopped: scheduled jobs will not start',
    };
  }
  const run = next ? `the ${when(next)} trading run` : 'the trading run';
  return {
    state: 'failed',
    level: 'critical',
    label: 'Stopped',
    detail: `No scheduler is running, so ${run} will not fire. Trading runs only start by hand.`,
    headline: `Scheduler stopped: ${run} will not fire`,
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
  if (!run) return { text: 'No trading run yet', late: false };
  const at = new Date(run.started_at);
  if (Number.isNaN(at.getTime())) return { text: formatDay(run.started_at), late: false };
  const days = Math.floor((now.getTime() - at.getTime()) / 86_400_000);
  const ago = days <= 0 ? 'today' : days === 1 ? '1 day ago' : `${days} days ago`;
  return {
    text: `${formatDay(run.as_of ?? run.started_at)}, ${ago}`,
    late: weekdaysBetween(at, now) > 1,
  };
}

// ---- degraded blocks (P49) --------------------------------------------------

type DegradedBlock = DegradedBlockView['block'];

const DEGRADED: Readonly<Record<DegradedBlock, { title: string; link: string | null }>> = {
  backfill_status: { title: 'Backfill status', link: '/data/backfill' },
  state_queries: { title: 'State database', link: null },
  assistant_model: { title: 'Assistant model', link: '/assistant' },
  lab_job: { title: 'Lab job', link: '/lab' },
};

/** A degraded block's name in plain words. */
export function degradedTitle(block: DegradedBlock): string {
  return DEGRADED[block]?.title ?? humanize(block);
}

/** Where to look at a degraded block, when a page shows it. */
export function degradedLink(block: DegradedBlock): string | null {
  return DEGRADED[block]?.link ?? null;
}
