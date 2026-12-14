import type { ManualOrderResult } from '../../api/models';
import type { TicketLine } from '../../core/confirm/confirm.service';
import { formatDateTime, formatMoney } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';

/** The server's reasons for a missing cost or margin, so they can be translated. */
export const BROKER_NOTES = [
  msg("This broker gives no cost or margin preview, so the costs are Stonks' own estimate."),
  msg(
    "The broker could not preview this order, so the costs are Stonks' own estimate and the margin is not known.",
  ),
] as const;

/**
 * The broker's latest quote, next to the lake close the order was checked at
 * (REQ-EXEC-MAN-12). "Delayed" is part of the figure, never only a colour.
 * A paper order has no broker, so no line.
 */
export function brokerQuoteLine(r: ManualOrderResult, currency: string): TicketLine[] {
  if (!r.broker) return [];
  const q = r.broker.quote;
  if (!q) return [{ label: t('Broker quote'), value: t('None right now') }];
  const money = (v: number | null): string =>
    v === null ? t('none') : formatMoney(v, { currency: q.currency ?? currency });
  return [
    {
      label: q.delayed ? t('Broker quote (delayed)') : t('Broker quote'),
      value: t('Bid {bid}, ask {ask}, last {last}', {
        bid: money(q.bid),
        ask: money(q.ask),
        last: money(q.last),
      }),
    },
    { label: t('Quote time'), value: formatDateTime(q.as_of) },
  ];
}

/**
 * The broker's own answer for this order (REQ-EXEC-MAN-11): its commission,
 * the margin and the buying power it will use, each in the portfolio's
 * currency, or why it could not say.
 */
export function brokerCostLines(r: ManualOrderResult): TicketLine[] {
  const b = r.broker;
  if (!b) return [];
  const lines: TicketLine[] = [];
  if (b.commission !== null && b.commission !== undefined) {
    lines.push({
      label: t('Broker commission'),
      value: t('about {amount}', {
        amount: formatMoney(b.commission, { currency: b.commission_currency ?? undefined }),
      }),
    });
  }
  const m = b.margin;
  if (m) {
    const money = (v: number): string => formatMoney(v, { currency: m.currency });
    lines.push({ label: t('Margin change'), value: money(m.initial_margin_change) });
    if (typeof m.buying_power_used === 'number' && typeof m.buying_power_after === 'number') {
      lines.push({
        label: t('Buying power used'),
        value: t('{used}, {left} left after', {
          used: money(m.buying_power_used),
          left: money(m.buying_power_after),
        }),
      });
    }
  }
  if (b.warning) lines.push({ label: t('Broker warning'), value: b.warning, text: true });
  if (b.note) lines.push({ label: t('From the broker'), value: t(b.note), text: true });
  return lines;
}
