import type { BackfillPhaseView, BackfillStatusView } from '../../api/models';
import { formatNumber } from '../../core/format/format';

export type BackfillState = BackfillStatusView['state'];

/** The state in one or two words, for the pill. */
export const BACKFILL_STATE_WORDS: Record<BackfillState, string> = {
  off: 'Off in the app',
  idle: 'Not started',
  running: 'Running',
  pausing: 'Pausing',
  paused: 'Paused',
  finished: 'Finished',
  stopped: 'Stopped',
  failed: 'Failed',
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
  return `${count(n)} ${n === 1 ? 'part' : 'parts'}`;
}

/** What the backfill is doing, in one sentence. */
export function backfillSentence(v: BackfillStatusView): string {
  switch (v.state) {
    case 'off':
      return 'The backfill is not set to run inside the app on this server.';
    case 'idle':
      return 'Not started in the app yet.';
    case 'running':
      return `Running. ${parts(v.units_done ?? 0)} stored, ${count(v.units_failed ?? 0)} failed in this run.`;
    case 'pausing':
      return 'Pausing. It stops once the batch in flight is stored.';
    case 'paused':
      return 'Paused. Resume picks up where it stopped.';
    case 'finished':
      return 'Finished. Every phase it was asked to run is done.';
    case 'stopped':
      return v.detail ? `Stopped: ${v.detail}` : 'Stopped. Resume picks up where it stopped.';
    case 'failed':
      return `Stopped with an error: ${v.error ?? v.detail ?? 'no message recorded.'}`;
  }
}

/** "1,300 of 5,000 calls today. 3,700 left." */
export function budgetLine(v: BackfillStatusView): string {
  return `${count(v.today.calls)} of ${count(v.daily_budget)} calls today. ${count(v.calls_left)} left.`;
}

/** The vendor's own counter, when it reported one: "1,450 of 100,000". */
export function vendorLine(v: BackfillStatusView): string | null {
  const { vendor_used: used, vendor_limit: limit } = v.today;
  if (used == null) return null;
  return limit == null ? count(used) : `${count(used)} of ${count(limit)}`;
}

/** "About 3 days" at the budget, or null without one. */
export function etaLine(v: BackfillStatusView): string | null {
  const days = v.eta_days;
  if (days == null || !Number.isFinite(days)) return null;
  if (days <= 0) return 'Nothing left to fetch';
  if (days < 1) return 'Less than a day at this budget';
  const n = Math.ceil(days);
  return `About ${n} ${n === 1 ? 'day' : 'days'} at this budget`;
}

/** Units left in a phase, or "Not listed yet" before its units are listed. */
export function phaseLeft(p: BackfillPhaseView): string {
  return p.listed ? count(p.remaining) : 'Not listed yet';
}
