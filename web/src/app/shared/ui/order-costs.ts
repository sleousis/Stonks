import type { OrderCostEstimate } from '../../api/models';
import type { TicketLine } from '../../core/confirm/confirm.service';
import { formatMoney } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';

/** The label of the cost line on every order ticket (docs/design/vocabulary.md). */
export const COSTS_LABEL = msg('Costs and fees');

/**
 * The cost model's estimate summed over orders: null when none of them has
 * one (an old server, or no price).
 */
export function totalCosts(
  estimates: readonly (OrderCostEstimate | null | undefined)[],
): number | null {
  const known = estimates.filter((e): e is OrderCostEstimate => !!e);
  return known.length ? known.reduce((sum, e) => sum + e.total, 0) : null;
}

/** The part of the orders' costs that a market takes as tax. */
export function totalTaxes(estimates: readonly (OrderCostEstimate | null | undefined)[]): number {
  return estimates.reduce((sum, e) => sum + (e?.taxes ?? 0), 0);
}

/**
 * "Costs and fees: about $1.23" for an order ticket, paper included
 * (REQ-UX-MONEY-8). Without an estimate the line still shows, so a ticket
 * never looks free when nobody could say. A market tax, such as UK stamp
 * duty, is named, because it is often most of the cost.
 */
export function costsLine(
  total: number | null,
  currency: string | null | undefined,
  taxes = 0,
): TicketLine {
  const money = (v: number) => formatMoney(v, { currency });
  return {
    label: COSTS_LABEL,
    value:
      total === null
        ? t('Not known')
        : taxes > 0
          ? t('about {amount}, of which {tax} is tax', { amount: money(total), tax: money(taxes) })
          : t('about {amount}', { amount: money(total) }),
  };
}
