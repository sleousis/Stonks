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

/**
 * "Costs and fees: about $1.23" for an order ticket, paper included
 * (REQ-UX-MONEY-8). Without an estimate the line still shows, so a ticket
 * never looks free when nobody could say.
 */
export function costsLine(total: number | null, currency: string | null | undefined): TicketLine {
  return {
    label: COSTS_LABEL,
    value:
      total === null
        ? t('Not known')
        : t('about {amount}', { amount: formatMoney(total, { currency }) }),
  };
}
