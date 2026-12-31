import type { FillView, ManualOrderResult } from '../../api/models';
import { BROKER_NOTES, bookLines, brokerCostLines, brokerQuoteLine } from './broker-preview';
import { feeInBookCurrency } from './fill-source';
import { orderLines } from './manual-ticket.page';

const BROKER: NonNullable<ManualOrderResult['broker']> = {
  quote: {
    bid: 100.4,
    ask: 100.6,
    last: 100.5,
    as_of: '2026-04-02T15:00:00Z',
    delayed: true,
    currency: 'USD',
  },
  commission: 0.9,
  commission_currency: 'EUR',
  margin: {
    currency: 'EUR',
    initial_margin_change: 450,
    maintenance_margin_change: 450,
    buying_power: 10_000,
    buying_power_used: 450,
    buying_power_after: 9_550,
  },
  warning: null,
  note: null,
};

function result(broker: ManualOrderResult['broker']): ManualOrderResult {
  return {
    mode: 'paper',
    client_id: 'manual:pf_1:k1',
    portfolio_id: 'pf_1',
    ticker: 'AAA.US',
    side: 'buy',
    quantity: 5,
    requested_quantity: 5,
    order_type: 'market',
    limit_price: null,
    reference_price: 100,
    status: 'preview',
    live: true,
    adjustments: [],
    halt: null,
    broker,
  };
}

const value = (lines: { label: string; value: string }[], label: string) =>
  lines.find((l) => l.label === label)?.value;

describe('broker preview lines', () => {
  it('shows bid, ask and last next to the last close, named as delayed (REQ-EXEC-MAN-12)', () => {
    const lines = orderLines(result(BROKER), 'Live book');
    const labels = lines.map((l) => l.label);
    const quote = labels.indexOf('Broker quote (delayed)');
    expect(quote).toBe(labels.indexOf('Last close') + 1);
    expect(lines[quote].value).toMatch(/Bid .*100\.40, ask .*100\.60, last .*100\.50/);
  });

  it('a real-time quote carries no delayed label', () => {
    const live = { ...BROKER, quote: { ...BROKER.quote!, delayed: false } };
    expect(brokerQuoteLine(result(live))[0].label).toBe('Broker quote');
  });

  it('says when the broker has no quote', () => {
    const lines = brokerQuoteLine(result({ ...BROKER, quote: null }));
    expect(value(lines, 'Broker quote')).toBe('None right now');
  });

  it('shows commission, margin and buying power with the quantity (REQ-EXEC-MAN-11)', () => {
    const lines = orderLines(result(BROKER), 'Live book');
    expect(value(lines, 'Quantity')).toBe('5');
    expect(value(lines, 'Broker commission')).toMatch(/about .*0\.90/);
    expect(value(lines, 'Margin change')).toMatch(/€.*450\.00|450\.00.*€/);
    expect(value(lines, 'Buying power used')).toMatch(/450\.00.*9,550\.00.* left after/);
  });

  it('says why the margin is missing, and shows the warning of the broker', () => {
    const lines = brokerCostLines(
      result({ quote: null, note: BROKER_NOTES[0], warning: 'Order size is small' }),
    );
    expect(value(lines, 'From the broker')).toContain('gives no cost or margin preview');
    expect(value(lines, 'Broker warning')).toBe('Order size is small');
    expect(value(lines, 'Margin change')).toBeUndefined();
  });

  const DEPTH = {
    bid: 100.4,
    ask: 100.6,
    spread: 0.2,
    spread_bps: 19.9,
    levels: 3,
    quantity: 5,
    beyond: 0,
    average_price: 100.65,
    worst_price: 100.7,
    cost: 0.75,
    cost_bps: 14.9,
    currency: 'USD',
    as_of: '2026-04-02T15:00:00Z',
  };

  it('shows the spread and the cost through the order book (REQ-LEAD-TICK-5)', () => {
    const lines = orderLines(result({ ...BROKER, depth: DEPTH }), 'Live book');
    expect(value(lines, 'Spread')).toMatch(/0\.20, 19\.9 bps/);
    expect(value(lines, 'Cost to fill now')).toMatch(/about .*0\.75, 14\.9 bps/);
    expect(value(lines, 'Average fill price')).toMatch(/100\.65, the last part at .*100\.70/);
    expect(value(lines, 'Not covered')).toBeUndefined();
  });

  it('says what the book cannot fill, and falls back to the normal lines without a book', () => {
    const thin = bookLines(result({ ...BROKER, depth: { ...DEPTH, quantity: 3, beyond: 2 } }));
    expect(value(thin, 'Not covered')).toContain('3 of 5');
    expect(bookLines(result({ ...BROKER, depth: null }))).toEqual([]);
    expect(bookLines(result(null))).toEqual([]);
    const plain = orderLines(result({ ...BROKER, depth: null }), 'Live book');
    expect(plain.map((l) => l.label)).toContain('Broker commission');
  });

  it('a paper order has no broker lines', () => {
    expect(brokerQuoteLine(result(null))).toEqual([]);
    expect(brokerCostLines(result(null))).toEqual([]);
  });
});

describe('feeInBookCurrency (REQ-EXEC-ORD-7)', () => {
  const fill = (over: Partial<FillView>) => ({ fee: 2, ...over }) as FillView;

  it('shows the fee in the portfolio currency with the stored rate', () => {
    const [item] = feeInBookCurrency(fill({ fee_currency: 'USD', fee_fx_rate: 0.9 }), 'EUR');
    expect(item.label).toBe('Fee in EUR');
    expect(item.text).toMatch(/1\.80.* at 0\.9/);
  });

  it('never guesses a missing rate', () => {
    const [item] = feeInBookCurrency(fill({ fee_currency: 'USD', fee_fx_rate: null }), 'EUR');
    expect(item.text).toBe('Not known yet');
  });

  it('adds nothing when the fee is already in it', () => {
    expect(feeInBookCurrency(fill({ fee_currency: 'EUR', fee_fx_rate: 1 }), 'EUR')).toEqual([]);
    expect(feeInBookCurrency(fill({}), 'EUR')).toEqual([]);
  });
});
