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

type Cancels = Pick<HaltView, 'cancels' | 'cancels_failed_elsewhere'>;

/** How many of your orders came to `status`. */
const count = (h: Cancels, status: HaltCancel['status']) =>
  (h.cancels ?? []).filter((c) => c.status === status).length;

const counted = (n: number, one: string, many: string) =>
  n === 0 ? '' : n === 1 ? t(one) : t(many, { n });

/**
 * The orders Stop trading could not cancel, or nothing: yours, then how many
 * in other people's portfolios for an admin or the deputy who stopped them
 * all. Those are a number only, because their orders are private.
 */
export function notCancelledText(h: Cancels): string {
  return [
    counted(
      count(h, 'failed'),
      msg('1 order at your broker is NOT cancelled.'),
      msg('{n} orders at your broker are NOT cancelled.'),
    ),
    counted(
      h.cancels_failed_elsewhere ?? 0,
      msg("1 order in another person's portfolio is NOT cancelled."),
      msg("{n} orders in other people's portfolios are NOT cancelled."),
    ),
  ]
    .filter(Boolean)
    .join(' ');
}

/**
 * "1 order at your broker is NOT cancelled. 2 orders at your broker are
 * cancelled.": what came of the cancels so far, failures first. Empty when
 * Stop trading had nothing to cancel.
 */
export function haltCancelText(h: Cancels): string {
  const rest = COUNTS.map(([status, one, many]) => counted(count(h, status), one, many));
  return [notCancelledText(h), ...rest].filter(Boolean).join(' ');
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
