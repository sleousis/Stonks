import type { StrategyStatus } from '../api/models';
import type { SubscriptionMode } from '../api/subscriptions.service';
import { msg, t } from '../core/i18n/translate';
import { openWord, plainValue } from '../core/http/open-enum';

/**
 * One vocabulary for a strategy's status, used by Studio, Strategies and
 * every page that names a status (docs/design/vocabulary.md). The API still
 * says shadow, active and retired: people see On trial, Approved and
 * Retired. "Live" is never a strategy word: it only means real money at a
 * broker, which is the portfolio's stage, not the strategy's.
 */
export type LifecycleAction = 'paper' | 'live' | 'pause' | 'stop';

export interface LifecycleWords {
  /** The button label, naming the action. */
  label: string;
  /** The status the API moves the strategy to. */
  target: StrategyStatus;
  /** The success toast, with the same verb. */
  done: (name: string) => string;
}

export const LIFECYCLE: Readonly<Record<LifecycleAction, LifecycleWords>> = {
  paper: {
    label: msg('Put on trial'),
    target: 'shadow',
    done: (name) =>
      t('{name} is on trial. Its test book starts with the next trading run.', { name }),
  },
  live: {
    label: msg('Approve'),
    target: 'active',
    done: (name) => t('{name} is approved. It trades for the people who follow it.', { name }),
  },
  pause: {
    label: msg('Back on trial'),
    target: 'shadow',
    done: (name) => t('{name} is back on trial.', { name }),
  },
  stop: {
    label: msg('Retire'),
    target: 'retired',
    done: (name) => t('Retired {name}. It no longer decides.', { name }),
  },
};

/** The steps of a strategy's status ladder, in order. */
export type Stage = 'draft' | 'trial' | 'approved' | 'retired';

export const STAGES: readonly { id: Stage; label: string; detail: string }[] = [
  { id: 'draft', label: msg('Draft'), detail: msg('Being built. Not tested by the system yet.') },
  {
    id: 'trial',
    label: msg('On trial'),
    detail: msg('Paper-tested on its own test book every run'),
  },
  {
    id: 'approved',
    label: msg('Approved'),
    detail: msg('Passed the approval check. It trades for the people who follow it.'),
  },
  { id: 'retired', label: msg('Retired'), detail: msg('It no longer decides.') },
];

/** The words people see for an API status. */
export const STATUS_WORDS: Readonly<Record<StrategyStatus, string>> = {
  shadow: msg('On trial'),
  active: msg('Approved'),
  retired: msg('Retired'),
};

/** A status in the words people see, or as plain text when it is new (REQ-API-CONTRACT-9). */
export function statusWord(status: string | null | undefined): string {
  return openWord(STATUS_WORDS, status);
}

/**
 * An approval without a passing check has its own word, so "Approved" always
 * means that it passed (U-14). The same words as the server's status_label.
 */
export const OVERRIDE_WORD = msg('Approved by override');

/** A strategy's status in the words people see, an approval by override named as one. */
export function strategyStatusWord(s: {
  status: string;
  approved_by_override?: boolean | null;
}): string {
  return s.status === 'active' && s.approved_by_override ? t(OVERRIDE_WORD) : statusWord(s.status);
}

/**
 * The one rule for following a strategy on trial (U-14), said in the same
 * words by the glossary, the follow choices, Get set up and Studio's Ship.
 */
export const ON_TRIAL_RULE = msg(
  'You can follow it now: Alerts only sends its signals, and Paper starts to trade once it is approved.',
);

/** What each status means, in one plain sentence. */
export const STATUS_MEANING: Readonly<Record<StrategyStatus, string>> = {
  shadow: msg('The system paper-tests it on its own test book every run.'),
  active: msg('Approved: it trades for the people who follow it.'),
  retired: msg('It no longer decides.'),
};

/**
 * Server lines (gate details, auto blockers) still name the API's status
 * keys. This puts them in the words people read (UX-09).
 */
export function toTraderWords(text: string): string {
  return (
    text
      .replace(/'?promotion'? (preset|suite)/gi, 'full robustness tests')
      .replace(/\bpromotion\b/gi, 'approval')
      .replace(/\bsurvival (reports?|tests?)\b/gi, 'robustness tests')
      .replace(/\bnot active\b/gi, 'not approved yet')
      .replace(/\b(model|shadow|paper) book\b/gi, 'test book')
      .replace(/\b(days?) of paper trading\b/gi, '$1 on trial')
      .replace(/\bpaper trading results\b/gi, 'trial results')
      .replace(/\bpaper trades\b/gi, 'trial trades')
      // check-i18n: not shown on its own (a word swap inside a server sentence)
      .replace(/^paper trading, measured\b/i, 'On trial, measured')
      .replace(/\bfull test suite\b/gi, 'full robustness tests')
      .replace(/\bauto mode\b/gi, 'Automatic')
      .replace(/\bin shadow\b/gi, 'on trial')
      .replace(/\bshadow\b/gi, 'on trial')
  );
}

/** The status ladder step for a strategy (a Studio draft is `draft`). */
export function stageOf(status: StrategyStatus | 'draft'): Stage {
  if (status === 'draft') return 'draft';
  if (status === 'active') return 'approved';
  if (status === 'retired') return 'retired';
  return 'trial';
}

/** On trial with a passing go-live check: someone may approve it now. */
export function readyToApprove(
  status: StrategyStatus | 'draft',
  golivePassed: boolean | null | undefined,
): boolean {
  return status === 'shadow' && golivePassed === true;
}

/** Done, current or still to come, for a stage bar. */
export function stageState(stage: Stage, current: Stage): 'done' | 'current' | 'todo' {
  const order = STAGES.map((s) => s.id);
  const i = order.indexOf(stage);
  const c = order.indexOf(current);
  return i < c ? 'done' : i === c ? 'current' : 'todo';
}

export interface ModeOption {
  value: SubscriptionMode;
  label: string;
  /** One line on what the mode does. */
  help: string;
}

/**
 * How a person follows a strategy, in one set of words for Today and the
 * strategy page (UX-31, docs/design/vocabulary.md). Whether a trade uses
 * real money depends on the portfolio's stage, never on the mode.
 */
export const MODES: readonly ModeOption[] = [
  { value: 'notify', label: msg('Alerts only'), help: msg('You get its signals. Nothing trades.') },
  {
    value: 'paper',
    label: msg('Paper'),
    help: msg('It trades your paper portfolio. No real money.'),
  },
  {
    value: 'approve',
    label: msg('Approve each trade'),
    help: msg('Each trade waits for your approval as a ticket.'),
  },
  { value: 'auto', label: msg('Automatic'), help: msg('Trades go out without asking.') },
];

/** The words for a mode, or the raw value for one this console does not know. */
export function modeLabel(mode: string): string {
  const known = MODES.find((m) => m.value === mode);
  return known ? t(known.label) : plainValue(mode);
}
