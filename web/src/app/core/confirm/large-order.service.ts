import { Injectable, inject } from '@angular/core';

import type { LargeOrderView } from '../../api/generated/types.gen';
import { formatMoney, formatQuantity } from '../format/format';
import { ApiError } from '../http/api-error';
import { msg, t } from '../i18n/translate';
import { ConfirmService } from './confirm.service';

/** The whole amount a trader types to confirm a large order: "12345". */
export function largeAmountText(notional: number): string {
  return String(Math.round(notional));
}

/** The server's sentences (`production/fat_finger.py`) with their figures as named values. */
const REASONS: readonly [RegExp, string][] = [
  [
    /^it is (?<share>\S+) of the portfolio, above (?<limit>\S+) of its value$/,
    msg('it is {share} of the portfolio, above {limit} of its value'),
  ],
  [
    /^it is (?<times>\S+) times your usual order, above (?<limit>\S+) times your median of (?<median>\S+)$/,
    msg('it is {times} times your usual order, above {limit} times your median of {median}'),
  ],
  [
    /^it is (?<shares>\S+) shares, above the (?<limit>\S+) share confirmation level$/,
    msg('it is {shares} shares, above the {limit} share confirmation level'),
  ],
  [
    /^it is (?<shares>\S+) shares, (?<times>\S+) times your usual (?<usual>\S+)$/,
    msg('it is {shares} shares, {times} times your usual {usual}'),
  ],
];

/** One reason in the console language, or as it came when it is a new one. */
function reasonText(reason: string): string {
  for (const [shape, text] of REASONS) {
    const found = shape.exec(reason);
    if (found) return t(text, found.groups);
  }
  return reason;
}

/** Why an order is large, as one sentence: "It is 15% of the portfolio, above 10% of its value." */
export function largeReasonText(reasons: readonly string[]): string {
  if (!reasons.length) return t('It is much larger than usual.');
  const text = reasons
    .map(reasonText)
    .reduce((first, second) => t('{first}, and {second}', { first, second }));
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}.`;
}

/** The large order a refusal asks about (409 `large_order_unconfirmed`), else null. */
export function largeOrderOf(err: unknown): LargeOrderView | null {
  if (!(err instanceof ApiError) || err.code !== 'large_order_unconfirmed') return null;
  const large = err.problem['large_order'] as LargeOrderView | undefined;
  return large && Number.isFinite(large.notional) ? large : null;
}

/**
 * The fat-finger check (REQ-PORT-PRE-14): an order above 10% of the
 * portfolio or 5 times the trader's usual order asks a second time, with
 * the amount typed back in the portfolio currency. One question for every
 * flow that places an order: the ticket, a suggested order and a change.
 */
@Injectable({ providedIn: 'root' })
export class LargeOrderService {
  private readonly confirm = inject(ConfirmService);

  /** The amount to send, or null when the trader stops. */
  async ask(large: LargeOrderView): Promise<number | null> {
    const amount = largeAmountText(large.notional);
    const value = formatMoney(large.notional, { currency: large.currency });
    const ok = await this.confirm.confirm({
      // REQ-EXEC-MAN-14: the size in shares is named too.
      title: large.quantity
        ? t('This order is for {quantity} shares, worth {value}', {
            quantity: formatQuantity(large.quantity),
            value,
          })
        : t('This order is worth {value}', { value }),
      message: `${largeReasonText(large.reasons)} ${t('Type {amount} to place it.', { amount })}`,
      confirmLabel: t('Place this large order'),
      tone: 'danger',
      typedConfirmation: amount,
    });
    return ok ? Number(amount) : null;
  }

  /**
   * Send an order whose size the server judges. When it answers that the
   * order is large, ask, then send it again with the amount (and again when
   * the amount changed meanwhile). Null when the trader stops: nothing was
   * placed. Every other failure is the caller's.
   */
  async send<T>(post: (confirmAmount: number | null) => Promise<T>): Promise<T | null> {
    let amount: number | null = null;
    for (;;) {
      try {
        return await post(amount);
      } catch (err) {
        const large = largeOrderOf(err);
        if (!large) throw err;
        amount = await this.ask(large);
        if (amount === null) return null;
      }
    }
  }
}
