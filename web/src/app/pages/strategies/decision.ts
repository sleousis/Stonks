import type { StrategyStatus } from '../../api/models';
import { formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import type { PillTone } from '../../shared/ui/status-pill';

/**
 * One decision per strategy (F14): the single pill a list shows, plus one
 * line of evidence in plain words. Orange is never used here: being on
 * trial and an approval by override are normal states, shown neutrally,
 * so a real warning still stands out where it appears (F15).
 */
export type DecisionId = 'ready' | 'more_data' | 'failed' | 'approved' | 'override' | 'retired';

export interface Decision {
  id: DecisionId;
  /** The pill's words. */
  label: string;
  tone: PillTone;
  /** One line of evidence: trial days, return, tests. */
  evidence: string;
  /** A quiet tag next to the pill ("override"), or null. */
  tag: string | null;
}

/** What a decision is built from: the leaderboard row's fields, or fewer. */
export interface DecisionInput {
  status: StrategyStatus | string;
  /** The approval check's result, when known. */
  golive_passed?: boolean | null;
  survival_passed?: number | null;
  survival_total?: number | null;
  /** Days with a value on its test book. */
  days?: number | null;
  total_return?: number | null;
}

const LABELS: Readonly<Record<DecisionId, string>> = {
  ready: msg('Ready to approve'),
  more_data: msg('Needs more data'),
  failed: msg('Failed tests'),
  approved: msg('Approved'),
  override: msg('Approved'),
  retired: msg('Retired'),
};

const TONES: Readonly<Record<DecisionId, PillTone>> = {
  ready: 'positive',
  more_data: 'info',
  failed: 'negative',
  approved: 'positive',
  override: 'neutral',
  retired: 'neutral',
};

/** "+3.40%", or null when unknown. */
function signedPct(v: number | null | undefined): string | null {
  return v == null || !Number.isFinite(v) ? null : formatPercent(v, { signed: true });
}

/** "12 trial days, +3.40%, 7 of 7 tests passed": the evidence in one line. */
export function evidenceLine(input: DecisionInput): string {
  const parts: string[] = [];
  const days = input.days ?? 0;
  if (days > 0) {
    parts.push(days === 1 ? t('1 trial day') : t('{n} trial days', { n: days }));
    const ret = signedPct(input.total_return);
    if (ret) parts.push(ret);
  } else if (input.status !== 'retired') {
    parts.push(t('No trial days yet'));
  }
  const total = input.survival_total ?? 0;
  if (total > 0) {
    parts.push(
      t('{passed} of {total} tests passed', { passed: input.survival_passed ?? 0, total }),
    );
  } else if (input.status === 'shadow') parts.push(t('no tests yet'));
  return parts.join(', ');
}

/** The one decision for a strategy. */
export function decisionOf(input: DecisionInput): Decision {
  const id = decisionId(input);
  return {
    id,
    label: t(LABELS[id]),
    tone: TONES[id],
    evidence: evidenceLine(input),
    tag: id === 'override' ? t('by override') : null,
  };
}

function decisionId(input: DecisionInput): DecisionId {
  if (input.status === 'retired') return 'retired';
  if (input.status === 'active') return input.golive_passed === false ? 'override' : 'approved';
  const total = input.survival_total ?? 0;
  if (total > 0 && (input.survival_passed ?? 0) < total) return 'failed';
  if (input.golive_passed === true) return 'ready';
  return 'more_data';
}

/** Ready first (the ones to decide), then the rest on trial, then failed. */
export const DECISION_ORDER: Readonly<Record<DecisionId, number>> = {
  ready: 0,
  more_data: 1,
  failed: 2,
  approved: 3,
  override: 4,
  retired: 5,
};
