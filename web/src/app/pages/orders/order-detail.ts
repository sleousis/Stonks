import type { OrderView } from '../../api/models';
import { formatDateTime, formatMoney } from '../../core/format/format';
import type { DetailGroup, DetailItem } from '../../shared/ui/data-table/row-detail';

/** Fewer than half the rows have a value: the column moves into the row detail. */
export function mostlyEmpty<T>(rows: readonly T[], value: (row: T) => unknown): boolean {
  const filled = rows.filter((r) => {
    const v = value(r);
    return v !== null && v !== undefined && v !== '';
  }).length;
  return filled * 2 < rows.length || rows.length === 0;
}

/** "Market", "Limit at US$97.50" or "Stop at US$90.50". */
function orderType(o: OrderView): string {
  if (o.stop_price != null) return `Stop at ${formatMoney(o.stop_price)}`;
  if (o.limit_price != null) return `Limit at ${formatMoney(o.limit_price)}`;
  return 'Market';
}

/**
 * An order's row detail: the order itself, what it cost against its
 * decision price (filled orders with a known cost), and where it came from.
 */
export function orderDetail(o: OrderView, cost: number | null | undefined): DetailGroup[] {
  const order: DetailItem[] = [
    { label: 'Type', text: orderType(o) },
    { label: 'Created', text: formatDateTime(o.created_at), figure: true },
    { label: 'Updated', text: formatDateTime(o.updated_at), figure: true },
  ];
  const groups: DetailGroup[] = [{ title: 'Order', items: order }];
  if (cost != null) {
    groups.push({
      title: 'Costs',
      items: [{ label: 'Cost', text: formatMoney(cost), figure: true }],
    });
  }
  const manual = o.origin === 'manual' || !o.tick_id;
  groups.push({
    title: 'Source',
    items: [{ label: 'Placed by', text: manual ? 'By hand' : 'A trading run' }],
  });
  return groups;
}
