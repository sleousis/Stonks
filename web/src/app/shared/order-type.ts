import type { OrderView } from '../api/models';
import { formatPrice } from '../core/format/format';
import { t } from '../core/i18n/translate';

type Asked = Pick<OrderView, 'asked_order_type' | 'asked_limit_price' | 'stop_price' | 'currency'>;
type Capped = Pick<OrderView, 'side' | 'price_limit' | 'currency'>;

/**
 * What the person or the strategy asked for: "Market", "Limit at US$97.50"
 * or "Stop at US$90.50" (REQ-EXEC-ORD-16). The ledger's own `order_type` and
 * `limit_price` are the order as it was sent, where the price band turns a
 * market order into a limit nobody set, so no page prints those.
 */
export function askedType(o: Asked): string {
  if (o.stop_price != null) {
    return t('Stop at {price}', { price: formatPrice(o.stop_price, o.currency) });
  }
  if (o.asked_limit_price != null) {
    return t('Limit at {price}', { price: formatPrice(o.asked_limit_price, o.currency) });
  }
  return t('Market');
}

/** "At US$98.01 at most": the worst price the price band allows, null when it set none. */
export function priceLimitWords(o: Capped): string | null {
  if (o.price_limit == null) return null;
  const price = formatPrice(o.price_limit, o.currency);
  return o.side === 'sell'
    ? t('At {price} at least', { price })
    : t('At {price} at most', { price });
}
