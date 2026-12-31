import type { OrderView } from '../../api/models';
import { mostlyEmpty, orderDetail } from './order-detail';

function order(over: Partial<OrderView> = {}): OrderView {
  return {
    mode: 'paper',
    live: false,
    client_id: '2026-09-25:momentum-v3:AAA.US:buy',
    ticker: 'AAA.US',
    currency: 'USD',
    side: 'buy',
    quantity: 10,
    status: 'filled',
    order_type: 'market',
    limit_price: null,
    broker_order_id: null,
    strategy_id: 'momentum-v3',
    strategy_name: null,
    tick_id: 't1',
    created_at: '2026-09-25T20:45:00Z',
    updated_at: '2026-09-25T20:45:00Z',
    ...over,
  };
}

describe('order detail', () => {
  it('calls a column mostly empty when fewer than half its rows have a value', () => {
    const rows = [order(), order(), order({ limit_price: 10 })];
    expect(mostlyEmpty(rows, (o) => o.limit_price)).toBe(true);
    expect(mostlyEmpty([order({ limit_price: 1 }), order()], (o) => o.limit_price)).toBe(false);
    expect(mostlyEmpty([] as OrderView[], (o) => o.limit_price)).toBe(true);
  });

  it('groups the order, its costs and where it came from', () => {
    const groups = orderDetail(
      order({
        order_type: 'limit',
        limit_price: 97.5,
        asked_order_type: 'limit',
        asked_limit_price: 97.5,
      }),
      1.25,
    );
    expect(groups.map((g) => g.title)).toEqual(['Order', 'Costs', 'Source']);
    const items = Object.fromEntries(groups.flatMap((g) => g.items.map((i) => [i.label, i.text])));
    expect(items['Type']).toBe('Limit at $97.50');
    expect(items['Cost']).toBe('$1.25');
    expect(items['Placed by']).toBe('A trading run');
  });

  it('never shows the price band as a limit the person set (REQ-EXEC-ORD-16)', () => {
    const banded = { order_type: 'limit', limit_price: 98.01, price_limit: 98.01 };
    const items = Object.fromEntries(
      orderDetail(order(banded), null).flatMap((g) => g.items.map((i) => [i.label, i.text])),
    );
    expect(items['Type']).toBe('Market');
    expect(items['Price limit']).toBe('At $98.01 at most. Your risk rules set it.');
  });

  it('says market, stop and by hand in words, and leaves an unknown cost out', () => {
    const market = orderDetail(order({ origin: 'manual', tick_id: null }), null);
    const items = Object.fromEntries(market.flatMap((g) => g.items.map((i) => [i.label, i.text])));
    expect(items['Type']).toBe('Market');
    expect(items['Placed by']).toBe('By hand');
    expect(market.map((g) => g.title)).not.toContain('Costs');
    const stop = orderDetail(order({ stop_price: 90.5 }), undefined);
    expect(stop[0].items[0].text).toBe('Stop at $90.50');
  });

  it('shows what filled, at what average, and what was left (REQ-EXEC-ORD-10)', () => {
    const items = (o: OrderView) =>
      Object.fromEntries(
        orderDetail(o, null).flatMap((g) => g.items.map((i) => [i.label, i.text])),
      );
    const working = items(
      order({
        status: 'partially_filled',
        filled_quantity: 4,
        remaining_quantity: 6,
        avg_fill_price: 25,
      }),
    );
    expect(working['Filled']).toBe('4 of 10');
    expect(working['Average fill price']).toBe('$25.00');
    expect(working['Still working']).toBe('6');
    const ended = items(
      order({ status: 'cancelled', filled_quantity: 4, remaining_quantity: 6, avg_fill_price: 25 }),
    );
    expect(ended['Cancelled, not filled']).toBe('6');
    expect(ended['Still working']).toBeUndefined();
    const none = items(order({ status: 'pending', filled_quantity: 0, remaining_quantity: 10 }));
    expect(none['Filled']).toBeUndefined();
  });
});
