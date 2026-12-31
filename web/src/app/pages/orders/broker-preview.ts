import type { ManualOrderResult } from '../../api/models';
import type { TicketLine } from '../../core/confirm/confirm.service';
import {
  formatDateTime,
  formatMoney,
  formatNumber,
  formatPrice,
  formatQuantity,
} from '../../core/format/format';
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
export function brokerQuoteLine(r: ManualOrderResult): TicketLine[] {
  if (!r.broker) return [];
  const q = r.broker.quote;
  if (!q) return [{ label: t('Broker quote'), value: t('None right now') }];
  const money = (v: number | null): string =>
    v === null ? t('none') : formatPrice(v, q.currency ?? r.currency);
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
 * The order against the broker's order book of this moment (REQ-LEAD-TICK-5):
 * the spread, and what filling it through the book costs over the middle
 * price. Without a fresh book the normal cost line stands alone.
 */
export function bookLines(r: ManualOrderResult): TicketLine[] {
  const d = r.broker?.depth;
  if (!d) return [];
  const currency = d.currency ?? r.currency;
  const bps = (v: number): string => formatNumber(v, { digits: 1 });
  const lines: TicketLine[] = [
    {
      label: t('Spread'),
      value: t('{spread}, {bps} bps', {
        spread: formatPrice(d.spread, currency),
        bps: bps(d.spread_bps),
      }),
    },
    {
      label: t('Cost to fill now'),
      value: t('about {amount}, {bps} bps', {
        amount: formatMoney(d.cost, { currency }),
        bps: bps(d.cost_bps),
      }),
    },
    {
      label: t('Average fill price'),
      value:
        d.levels === 1
          ? t('{price}, at the best price', { price: formatPrice(d.average_price, currency) })
          : t('{price}, the last part at {worst}', {
              price: formatPrice(d.average_price, currency),
              worst: formatPrice(d.worst_price, currency),
            }),
    },
  ];
  if (d.beyond > 0) {
    lines.push({
      label: t('Not covered'),
      value: t(
        'The market shows {filled} of {total} at these prices. The rest waits, or fills at a worse price.',
        { filled: formatQuantity(d.quantity), total: formatQuantity(r.quantity) },
      ),
      text: true,
    });
  }
  return lines;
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
