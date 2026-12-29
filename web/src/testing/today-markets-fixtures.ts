import type { ExchangeState, MoveReason, Mover, TodayMarketsView } from '../app/api/models';

/** Monday 21 December 2026, 15:00 UTC: New York is open, London still is. */
export const MARKETS_NOW = Date.parse('2026-12-21T15:00:00Z');

export function exchange(over: Partial<ExchangeState> = {}): ExchangeState {
  return {
    calendar: 'XNYS',
    instruments: 2,
    is_open: true,
    always_open: false,
    opens_at: '2026-12-22T14:30:00Z',
    closes_at: '2026-12-21T21:00:00Z',
    early_close: false,
    holiday: false,
    time_zone: 'America/New_York',
    ...over,
  };
}

export function reason(over: Partial<MoveReason> & Pick<MoveReason, 'kind'>): MoveReason {
  return { day: '2026-12-21', reported: false, ...over };
}

export function mover(over: Partial<Mover> = {}): Mover {
  return {
    ticker: 'AAPL.US',
    name: 'Apple Inc.',
    held: true,
    last: 231.1,
    currency: 'USD',
    change_pct: 0.042,
    usual_pct: 0.012,
    previous_day: '2026-12-18',
    day: '2026-12-21',
    reasons: [],
    ...over,
  };
}

/** What `GET /api/today/markets` answers for somebody with nothing stored about them. */
export function markets(over: Partial<TodayMarketsView> = {}): TodayMarketsView {
  return {
    read_at: '2026-12-21T15:00:00Z',
    held: 0,
    watched: 0,
    movers: [],
    quiet: 0,
    unpriced: [],
    unpriced_count: 0,
    exchanges: [],
    follows_exchanges: false,
    indices: [],
    headlines: [],
    headlines_about: 'market',
    missing: [],
    unread: [],
    data_as_of: null,
    ...over,
  };
}
