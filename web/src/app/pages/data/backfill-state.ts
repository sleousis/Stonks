import type { BackfillPhaseView, BackfillStatusView } from '../../api/models';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';

export type BackfillState = BackfillStatusView['state'];

/** The state in one or two words, for the pill. */
export const BACKFILL_STATE_WORDS: Record<BackfillState, string> = {
  off: msg('Off in the app'),
  idle: msg('Not started'),
  running: msg('Running'),
  pausing: msg('Pausing'),
  paused: msg('Paused'),
  finished: msg('Finished'),
  stopped: msg('Stopped'),
  failed: msg('Failed'),
};

/** The pill's status key: its tone and shape (a turning ring while it works). */
export const BACKFILL_STATE_PILL: Record<BackfillState, string> = {
  off: 'disabled',
  idle: 'to_do',
  running: 'running',
  pausing: 'running',
  paused: 'paused',
  finished: 'done',
  stopped: 'paused',
  failed: 'failed',
};

const count = (n: number) => formatNumber(n, { digits: 0 });

function parts(n: number): string {
  return n === 1 ? t('{n} part', { n: count(n) }) : t('{n} parts', { n: count(n) });
}

/** It paused itself: the data disk fell below the space it needs (REQ-DATA-BF-15). */
export function pausedByDisk(v: BackfillStatusView): boolean {
  return v.state === 'paused' && v.last_stop === 'disk' && !!v.detail;
}

/**
 * Whether Resume makes sense: it is paused or stopped, or it finished and
 * failed parts were given new attempts since.
 */
export function canResume(v: BackfillStatusView): boolean {
  if (v.state === 'paused' || v.state === 'stopped') return true;
  return v.state === 'finished' && v.phases.some((p) => p.retry > 0);
}

/** What the backfill is doing, in one sentence. */
export function backfillSentence(v: BackfillStatusView): string {
  switch (v.state) {
    case 'off':
      return t('The backfill is not set to run inside the app on this server.');
    case 'idle':
      return t('Not started in the app yet.');
    case 'running':
      return t('Running. {parts} stored, {failed} failed in this run.', {
        parts: parts(v.units_done ?? 0),
        failed: count(v.units_failed ?? 0),
      });
    case 'pausing':
      return t('Pausing. It stops once the batch in flight is stored.');
    case 'paused':
      if (pausedByDisk(v)) return t('Paused by itself: {detail}', { detail: v.detail ?? '' });
      return t('Paused. Resume picks up where it stopped.');
    case 'finished':
      return t('Finished. Every phase it was asked to run is done.');
    case 'stopped':
      return v.detail
        ? t('Stopped: {detail}', { detail: v.detail })
        : t('Stopped. Resume picks up where it stopped.');
    case 'failed':
      return t('Stopped with an error: {error}', {
        error: v.error ?? v.detail ?? t('no message recorded.'),
      });
  }
}

/** "1,300 of 5,000 calls today. 3,700 left." */
export function budgetLine(v: BackfillStatusView): string {
  return t('{calls} of {budget} calls today. {left} left.', {
    calls: count(v.today.calls),
    budget: count(v.daily_budget),
    left: count(v.calls_left),
  });
}

/** The vendor's own counter, when it reported one: "1,450 of 100,000". */
export function vendorLine(v: BackfillStatusView): string | null {
  const { vendor_used: used, vendor_limit: limit } = v.today;
  if (used == null) return null;
  return limit == null
    ? count(used)
    : t('{used} of {limit}', { used: count(used), limit: count(limit) });
}

/** "About 3 days" at the budget, or null without one. */
export function etaLine(v: BackfillStatusView): string | null {
  const days = v.eta_days;
  if (days == null || !Number.isFinite(days)) return null;
  if (days <= 0) return t('Nothing left to fetch');
  if (days < 1) return t('Less than a day at this budget');
  const n = Math.ceil(days);
  return n === 1
    ? t('About {n} day at this budget', { n })
    : t('About {n} days at this budget', { n });
}

/** Units left in a phase, or "Not listed yet" before its units are listed. */
export function phaseLeft(p: BackfillPhaseView): string {
  return p.listed ? count(p.remaining) : t('Not listed yet');
}

/** "Identifiers" for "Identifiers (ISIN, CUSIP, CIK, FIGI, LEI)": the words before a comma or bracket. */
export function shortPhaseTitle(title: string): string {
  const cut = title.replace(/\s*\([^)]*\)/g, '').split(',')[0];
  return cut.trim() || title;
}

/** A phase that reads free sources and spends no vendor calls. */
export function phaseIsFree(title: string): boolean {
  return /\(free\)/i.test(title);
}

/** Share of a phase's parts finished (done or failed), 0 to 1; null before listing. */
export function phaseProgress(p: BackfillPhaseView): number | null {
  if (!p.listed) return null;
  const total = p.done + p.failed + p.retry + p.remaining;
  return total > 0 ? (p.done + p.failed) / total : 1;
}

/** Days the phase's calls left take at the daily budget; null without either. */
export function phaseEtaDays(p: BackfillPhaseView, dailyBudget: number): number | null {
  if (p.calls_left == null || dailyBudget <= 0) return null;
  return p.calls_left / dailyBudget;
}

/** The phase's time left in words: "About 3 days", "Under a day", "Done". */
export function phaseEta(p: BackfillPhaseView, dailyBudget: number): string {
  if (!p.listed) return '–';
  if (p.remaining === 0 && p.retry === 0) return t('Done');
  const days = phaseEtaDays(p, dailyBudget);
  if (days == null) return '–';
  if (days < 1) return t('Under a day');
  const n = Math.ceil(days);
  return n === 1 ? t('About {n} day', { n }) : t('About {n} days', { n });
}

/** Why every phase count is zero, said once above the phases. */
export function phaseZeroNote(v: Pick<BackfillStatusView, 'state'>): string {
  switch (v.state) {
    case 'off':
      // "Turn it on" above says why; the note does not repeat it.
      return t('Nothing has run here yet.');
    case 'idle':
      return t('Not started yet: each phase lists its parts when the backfill first runs.');
    case 'running':
    case 'pausing':
      return t('Starting: each phase lists its parts as the backfill reaches it.');
    default:
      return t('No phase has listed its parts yet.');
  }
}
