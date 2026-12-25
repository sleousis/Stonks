import type { HaltView } from '../../api/models';
import { msg, t } from '../i18n/translate';

export type HaltCancel = NonNullable<HaltView['cancels']>[number];

/** One broker order's cancel, in a word or two (REQ-PORT-HALT-9). */
export const CANCEL_STATUS_LABEL: Record<HaltCancel['status'], string> = {
  waiting: msg('Cancelling…'),
  sent: msg('Cancel sent'),
  confirmed: msg('Cancelled'),
  filled: msg('Filled before the cancel'),
  failed: msg('Not cancelled'),
};

/** What happens or what to do after a cancel failed, or null. */
export function cancelNextStep(c: Pick<HaltCancel, 'next_step'>): string | null {
  if (c.next_step === 'again') {
    return t('Stonks tries again every few minutes. To be sure now, cancel it at your broker.');
  }
  if (c.next_step === 'by_hand') return t('Cancel it at your broker.');
  return null;
}

/** [status, one order, several orders] in the order the line names them. */
const COUNTS: readonly [HaltCancel['status'], string, string][] = [
  [
    'failed',
    msg('1 order at your broker is NOT cancelled.'),
    msg('{n} orders at your broker are NOT cancelled.'),
  ],
  [
    'waiting',
    msg('1 order at your broker is being cancelled.'),
    msg('{n} orders at your broker are being cancelled.'),
  ],
  [
    'sent',
    msg('1 cancel is sent and waits for your broker to confirm it.'),
    msg('{n} cancels are sent and wait for your broker to confirm them.'),
  ],
  [
    'confirmed',
    msg('1 order at your broker is cancelled.'),
    msg('{n} orders at your broker are cancelled.'),
  ],
  ['filled', msg('1 order filled first.'), msg('{n} orders filled first.')],
];

/**
 * "1 order at your broker is NOT cancelled. 2 orders at your broker are
 * cancelled.": what came of the cancels so far, failures first. Empty when
 * Stop trading had nothing to cancel.
 */
export function haltCancelText(h: Pick<HaltView, 'cancels'>): string {
  const all = h.cancels ?? [];
  return COUNTS.map(([status, one, many]) => {
    const n = all.filter((c) => c.status === status).length;
    return n === 0 ? null : n === 1 ? t(one) : t(many, { n });
  })
    .filter((line) => line !== null)
    .join(' ');
}

/** How long after a cancel went out its answer is watched closely. */
const SETTLE_MS = 2 * 60_000;

/** A cancel went out a moment ago and its result is still to come. */
export function cancelsSettling(h: Pick<HaltView, 'active' | 'cancels'>, now: number): boolean {
  return (
    h.active &&
    (h.cancels ?? []).some(
      (c) => (c.status === 'waiting' || c.status === 'sent') && now - Date.parse(c.at) < SETTLE_MS,
    )
  );
}
