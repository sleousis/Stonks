import type { AlertTriggerView } from '../app/api/models';

/** A price alert that fired on 250 and has moved since. */
export function trigger(over: Partial<AlertTriggerView> = {}): AlertTriggerView {
  return {
    ref: 'price.12',
    kind: 'price',
    ticker: 'UP.US',
    title: 'UP.US rose above 250 (breakout)',
    detail: 'It closed at 251.5 on the close of 2026-04-01.',
    rule_name: 'breakout',
    rule_state: 'same',
    condition: 'crosses_above',
    level: 250,
    pct: null,
    window_days: null,
    price: 251.5,
    price_as_of: '2026-04-01',
    fired_at: '2026-04-01T22:00:00Z',
    last_price: 260.25,
    last_price_as_of: '2026-04-03',
    currency: 'USD',
    tickers: [],
    matched: null,
    screen_id: null,
    strategy_id: null,
    ...over,
  };
}
