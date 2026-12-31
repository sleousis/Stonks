import type { GateCheckView, GateDayView } from '../api/models';
import { msg, t } from '../core/i18n/translate';
import type { PillTone } from './ui/status-pill';

export type LiveStage =
  | 'sim_paper'
  | 'gateway_readonly'
  | 'broker_paper'
  | 'exchange_practice'
  | 'live_small'
  | 'live_scale';

/**
 * The stages in order, lowest first, at a broker with a paper account. An
 * exchange with none has Practice in place of Broker paper: the API's `path`
 * says which a portfolio walks (REQ-LEAD-COIN-18).
 */
export const STAGES: readonly LiveStage[] = [
  'sim_paper',
  'gateway_readonly',
  'broker_paper',
  'live_small',
  'live_scale',
];

export interface StageWords {
  label: string;
  /** What the stage means, in one line. */
  means: string;
  /** Real money moves at this stage. */
  live: boolean;
}

export const STAGE_WORDS: Record<LiveStage, StageWords> = {
  // Getters, so each read is in the console language of the moment.
  sim_paper: {
    get label() {
      return t('Simulated');
    },
    get means() {
      return t('Stonks fills orders itself. Nothing reaches a broker.');
    },
    live: false,
  },
  gateway_readonly: {
    get label() {
      return t('Broker read-only');
    },
    get means() {
      return t('Connected to the broker to read holdings, cash and prices. No order is sent.');
    },
    live: false,
  },
  broker_paper: {
    get label() {
      return t('Broker paper');
    },
    get means() {
      return t("Orders go to the broker's paper account. No real money moves.");
    },
    live: false,
  },
  exchange_practice: {
    get label() {
      return t('Practice');
    },
    get means() {
      return t("Stonks fills orders itself at the exchange's current prices. No order is placed.");
    },
    live: false,
  },
  live_small: {
    get label() {
      return t('Real money, small');
    },
    get means() {
      return t('Real money, within the allocation you set and tight caps.');
    },
    live: true,
  },
  live_scale: {
    get label() {
      return t('Real money, full');
    },
    get means() {
      return t('Real money at your full allocation. Only you raise it, by hand.');
    },
    live: true,
  },
};

/**
 * A portfolio linked to a real broker, at any stage: the only kind that can
 * reach real money. Whether it trades real money now is `trading`.
 */
export function atBroker(p: { kind: string; trading: string }): boolean {
  return p.kind === 'broker' || p.trading === 'live';
}

/**
 * The paper stamp's word for a portfolio stage: "BROKER PAPER" at the
 * broker's paper account, else "PAPER" (Practice too: Stonks fills it).
 * Real money is always "LIVE".
 */
export function paperStampLabel(stage: string | null | undefined): string {
  return stage === 'broker_paper' ? t('BROKER PAPER') : t('PAPER');
}

/** How a portfolio reads next to its name in a list: "live", "broker paper" or nothing. */
export function portfolioModeNote(p: { trading: string; live_stage?: string | null }): string {
  if (p.trading === 'live') return ` (${t('live')})`;
  if (p.live_stage === 'exchange_practice') return ` (${t('practice')})`;
  return p.live_stage === 'broker_paper' ? ` (${t('broker paper')})` : '';
}

export function stageWords(stage: string): StageWords {
  return STAGE_WORDS[stage as LiveStage] ?? { label: stage, means: '', live: false };
}

/** A server sentence with stage ids ("live_small") put in trader words ("Real money, small"). */
export function stageText(text: string): string {
  return text.replace(
    /\b(sim_paper|gateway_readonly|broker_paper|exchange_practice|live_small|live_scale)\b/g,
    (id) => stageWords(id).label,
  );
}

/** Plain names of the gate checks, by the name the API gives them (F57). */
const CHECK_LABELS: Record<string, string> = {
  broker_linked: msg('Linked to a broker'),
  subscriptions: msg('Strategies follow it'),
  paper_days: msg('Paper days done'),
  strategies_active: msg('Its strategies are approved'),
  sessions: msg('Trading days at this stage'),
  clean_sessions: msg('Trouble-free days in a row'),
  reconciliation: msg('Stonks and the broker agree on what you hold'),
  allocation_set: msg('Allocation set'),
  account_profile_set: msg('Account profile saved'),
  protective_stops: msg('Protective stops, or the risk accepted'),
  kill_switch_drill: msg('Stop trading tested'),
  rehearsal_reauth: msg('Weekly broker sign-in rehearsed'),
  rehearsal_gateway_restart: msg('Broker link restart rehearsed'),
  rehearsal_forced_disconnect: msg('Lost connection rehearsed'),
  rehearsal_broker_outage: msg('Broker outage rehearsed'),
  rehearsal_downtime: msg('A day with the computer off rehearsed'),
  recent_replay: msg('Recent sessions replay cleanly'),
  tracking_error: msg("Trades like the strategy's test book"),
  filled_orders: msg('Real-money orders filled'),
  tca_gap: msg('Costs close to what was expected'),
  read_only_kept: msg('No order sent while read-only'),
  opening_auction: msg('Orders went in at the opening auction'),
  practice_path: msg('Practised where this broker lets you'),
  practice_cash: msg('An amount to practise with'),
  order_checks: msg('The exchange would take each order type'),
  top_stage: msg('Top stage'),
  uptime: msg('Broker link up in submit windows'),
  algos_in_paper: msg('Algos tried in paper'),
  preopen_quotes: msg('Pre-open prices from the broker'),
  intraday_sessions: msg('Practice days on real-time prices'),
  intraday_orders: msg('Practice orders filled'),
  intraday_no_drift: msg('Decides the same when replayed'),
  intraday_fill_cost: msg('Practice costs near the backtest'),
};

export function checkLabel(name: string): string {
  const known = CHECK_LABELS[name];
  return known ? t(known) : name.replaceAll('_', ' ');
}

/** Checks that count towards a number: the name says what, the text how far. */
const COUNTED_CHECKS: ReadonlySet<string> = new Set([
  'sessions',
  'clean_sessions',
  'paper_days',
  'filled_orders',
]);

/** A clean replay of recent sessions, as the server says it. */
const REPLAYED = /replayed without a problem over (\d+) sessions?$/;

/** Sentences of the gate report shown as they are, listed for the translation. */
export const GATE_SENTENCES: readonly string[] = [
  msg('no submit window checked by the broker health job yet'),
];

/**
 * Where a gate check stands, in the console's words (U-15). The server's own
 * sentence can carry a stage id or a command to type. A command is only of
 * use to an admin, so only an admin reads it.
 */
export function checkText(
  c: { name: string; detail: string; passed?: boolean | null; value?: unknown; required?: unknown },
  admin: boolean,
): string {
  if (COUNTED_CHECKS.has(c.name) && typeof c.value === 'number' && typeof c.required === 'number') {
    return t('{passed} of {total}', { passed: c.value, total: c.required });
  }
  const run = c.name === 'kill_switch_drill' || c.name.startsWith('rehearsal_');
  if (run && !admin && c.passed !== true) {
    if (c.value == null) return t('Not done yet. Your admin runs it.');
    return t(c.detail.split(': ')[0]);
  }
  const replayed = REPLAYED.exec(c.detail);
  if (replayed) {
    return t('The last {n} sessions replay without a problem.', { n: Number(replayed[1]) });
  }
  return stageText(t(c.detail));
}

export type CheckState = 'pass' | 'fail' | 'warn' | 'none';

/** Checks with no verdict that say something to know before moving up. */
const WARNING_CHECKS: ReadonlySet<string> = new Set(['algos_in_paper', 'preopen_quotes']);

/** Passed, failed, a warning, or not enough data yet (neither of the last
 * two blocks): the vocabulary's check words. */
export function checkState(
  check: Pick<GateCheckView, 'passed'> & Partial<Pick<GateCheckView, 'name'>>,
): CheckState {
  if (check.passed === true) return 'pass';
  if (check.passed === false) return 'fail';
  return check.name && WARNING_CHECKS.has(check.name) ? 'warn' : 'none';
}

/** How each check state's pill looks. */
export const CHECK_STATE_PILL: Record<CheckState, { status: string; tone: PillTone }> = {
  pass: { status: 'pass', tone: 'positive' },
  fail: { status: 'fail', tone: 'negative' },
  warn: { status: 'warning', tone: 'warn' },
  none: { status: 'not_yet', tone: 'neutral' },
};

export const CHECK_STATE_WORDS: Record<CheckState, string> = {
  get pass() {
    return t('Passed');
  },
  get fail() {
    return t('Failed');
  },
  get warn() {
    return t('Warning');
  },
  get none() {
    return t('Not enough data yet');
  },
};

/** Why a session was not clean, in plain words (empty: clean). */
export function dirtyReasons(day: GateDayView, maxRejectRate = 0.02): string[] {
  const out: string[] = [];
  const count = (n: number, one: string, many: string) => out.push(t(n === 1 ? one : many, { n }));
  if (day.drift_items)
    count(day.drift_items, msg('1 broker difference'), msg('{n} broker differences'));
  if (day.stuck_orders)
    count(day.stuck_orders, msg('1 order still open'), msg('{n} orders still open'));
  if (day.fills_missing_commission) {
    count(day.fills_missing_commission, msg('1 fill with no fee'), msg('{n} fills with no fee'));
  }
  if (day.orders_sent && day.reject_rate >= maxRejectRate) {
    out.push(t('{pct}% rejected', { pct: Math.round(day.reject_rate * 1000) / 10 }));
  }
  return out;
}

/** Where `stage` stands on `path`. Practice and Broker paper are the same step. */
export function stageStep(stage: string, path: readonly LiveStage[] = STAGES): number {
  const at = path.indexOf(stage as LiveStage);
  if (at >= 0) return at;
  if (stage === 'exchange_practice') return path.indexOf('broker_paper');
  return stage === 'broker_paper' ? path.indexOf('exchange_practice') : -1;
}

/** The stages a demotion may lead to: every stage of the path below `stage`. */
export function lowerStages(stage: string, path: readonly LiveStage[] = STAGES): LiveStage[] {
  const i = stageStep(stage, path);
  return i > 0 ? path.slice(0, i) : [];
}
