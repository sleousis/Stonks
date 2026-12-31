import type { OrderView } from '../../api/models';
import { formatDateTime, formatMoney, formatPrice, formatQuantity } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { askedType, priceLimitWords } from '../../shared/order-type';
import type { DetailGroup, DetailItem } from '../../shared/ui/data-table/row-detail';

/** Fewer than half the rows have a value: the column moves into the row detail. */
export function mostlyEmpty<T>(rows: readonly T[], value: (row: T) => unknown): boolean {
  const filled = rows.filter((r) => {
    const v = value(r);
    return v !== null && v !== undefined && v !== '';
  }).length;
  return filled * 2 < rows.length || rows.length === 0;
}

/**
 * An order's row detail: the order itself, what it cost against its
 * decision price (filled orders with a known cost), and where it came from.
 */
export function orderDetail(o: OrderView, cost: number | null | undefined): DetailGroup[] {
  const order: DetailItem[] = [
    { label: t('Type'), text: askedType(o) },
    { label: t('Created'), text: formatDateTime(o.created_at), figure: true },
    { label: t('Updated'), text: formatDateTime(o.updated_at), figure: true },
  ];
  const worst = priceLimitWords(o);
  if (worst)
    order.splice(1, 0, {
      label: t('Price limit'),
      text: `${worst}. ${t('Your risk rules set it.')}`,
    });
  order.push(...fillItems(o));
  const groups: DetailGroup[] = [{ title: t('Order'), items: order }];
  if (cost != null) {
    groups.push({
      title: t('Costs'),
      items: [
        { label: t('Cost'), text: formatMoney(cost, { currency: o.currency }), figure: true },
      ],
    });
  }
  const manual = o.origin === 'manual' || !o.tick_id;
  groups.push({
    title: t('Source'),
    items: [{ label: t('Placed by'), text: manual ? t('By hand') : t('A trading run') }],
  });
  return groups;
}

/**
 * A partly filled order (REQ-EXEC-ORD-10): what filled, at what average,
 * and the rest, still working while the order is open, else cancelled.
 */
function fillItems(o: OrderView): DetailItem[] {
  const filled = o.filled_quantity ?? 0;
  if (!(filled > 0)) return [];
  const items: DetailItem[] = [
    {
      label: t('Filled'),
      text: t('{filled} of {quantity}', {
        filled: formatQuantity(filled),
        quantity: formatQuantity(o.quantity),
      }),
      figure: true,
    },
  ];
  if (o.avg_fill_price != null) {
    items.push({
      label: t('Average fill price'),
      text: formatPrice(o.avg_fill_price, o.currency),
      figure: true,
    });
  }
  const rest = o.remaining_quantity ?? 0;
  if (rest > 0) {
    const open = o.status === 'pending' || o.status === 'partially_filled';
    items.push({
      label: open ? t('Still working') : t('Cancelled, not filled'),
      text: formatQuantity(rest),
      figure: true,
    });
  }
  return items;
}
