import type { PriceAlertView } from '../../api/models';
import {
  checkTimeText,
  conditionText,
  distanceToLevel,
  lastPrice,
  lastPriceNote,
  levelText,
} from './price-alert-text';

function alert(over: Partial<PriceAlertView> = {}): PriceAlertView {
  return {
    id: 'pa_1',
    name: null,
    target_kind: 'ticker',
    ticker: 'AAA.US',
    watchlist_id: null,
    condition: 'crosses_above',
    level: 250,
    currency: 'USD',
    pct: null,
    window_days: null,
    enabled: true,
    created_at: '2026-09-20T10:00:00Z',
    updated_at: '2026-09-20T10:00:00Z',
    ...over,
  };
}

const SEEN = { 'AAA.US': { price: 200, observed_at: '2026-12-04' } };

describe('price alert figures', () => {
  it('reads the last price a ticker alert saw', () => {
    expect(lastPrice(alert({ last_seen: SEEN }))).toBe(200);
    expect(lastPrice(alert())).toBeNull();
  });

  it('shows the last stored close, and says so, until the first check (REQ-NOTIF-PRICE-17)', () => {
    const fresh = alert({ last_close: 200, last_close_on: '2026-04-01' });
    expect(lastPrice(fresh)).toBe(200);
    expect(distanceToLevel(fresh)).toBeCloseTo(0.25);
    expect(lastPriceNote(fresh)).toBe('Close of 2026-04-01');
    expect(lastPriceNote({ ...fresh, last_seen: SEEN })).toBeNull();
    expect(lastPriceNote(alert())).toBeNull();
  });

  it('has no single last price for a watchlist alert', () => {
    const list = alert({ target_kind: 'watchlist', ticker: null, watchlist_id: 'wl_1' });
    expect(lastPrice({ ...list, last_seen: SEEN })).toBeNull();
  });

  it('says how far the price must move to reach the level, as a fraction', () => {
    expect(distanceToLevel(alert({ last_seen: SEEN }))).toBeCloseTo(0.25);
    expect(
      distanceToLevel(alert({ condition: 'crosses_below', level: 150, last_seen: SEEN })),
    ).toBeCloseTo(-0.25);
  });

  it('has no distance without a price or for a move alert', () => {
    expect(distanceToLevel(alert())).toBeNull();
    expect(
      distanceToLevel(
        alert({ condition: 'moves_pct', level: null, pct: 8, window_days: 5, last_seen: SEEN }),
      ),
    ).toBeNull();
  });

  it('says it reads daily closes and when', () => {
    expect(checkTimeText(alert({ check_minutes_after_close: 40 }))).toBe(
      'On daily closes, 40 min after the session close',
    );
    expect(checkTimeText(alert({ check_minutes_after_close: null }))).toBe(
      'On daily closes, but no check is scheduled',
    );
  });

  it('says when it is checked during the day too', () => {
    expect(checkTimeText(alert({ check_minutes_after_close: 40, checked_during_day: true }))).toBe(
      'While the market is open, and on the close 40 min after it',
    );
    expect(
      checkTimeText(alert({ check_minutes_after_close: null, checked_during_day: true })),
    ).toBe('While the market is open');
  });

  it('writes the level as a price, or the move and its window', () => {
    expect(levelText(alert())).toMatch(/^(US)?\$250\.00$/);
    expect(levelText(alert({ condition: 'moves_pct', level: null, pct: 8, window_days: 5 }))).toBe(
      '8% in 5 days',
    );
    expect(levelText(alert({ condition: 'moves_pct', level: null, pct: 3, window_days: 1 }))).toBe(
      '3% in 1 day',
    );
  });
});

describe('event alerts (REQ-NOTIF-EVENT-3)', () => {
  const event = (days_ahead: number) =>
    alert({ condition: 'earnings_within', level: null, days_ahead, last_seen: {} });

  it('say the event and its lead time, with no level or distance', () => {
    expect(conditionText(event(7))).toBe('Reports earnings within 7 days');
    expect(conditionText({ ...event(1), condition: 'ex_dividend_within' })).toBe(
      'Goes ex-dividend within 1 day',
    );
    expect(levelText(event(7))).toBe('7 days ahead');
    expect(distanceToLevel(event(7))).toBeNull();
    expect(checkTimeText({ ...event(7), check_minutes_after_close: 40 })).toBe(
      'Against the calendar, 40 min after the session close',
    );
  });
});
