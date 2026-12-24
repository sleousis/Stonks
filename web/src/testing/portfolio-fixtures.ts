import type { PortfolioRef } from '../app/api/portfolios.service';

/** What the API says of a broker that holds no stop (REQ-EXEC-DOWN-10). */
export const ETORO_STOP_NOTE =
  'eToro cannot hold a protective stop: Stonks can only send it market orders, and a stop has to wait at the broker until the price reaches it';

/** A portfolio as `GET /api/portfolios` lists it; only `id` and `name` are required here. */
export function book(
  over: Partial<PortfolioRef> & Pick<PortfolioRef, 'id' | 'name'>,
): PortfolioRef {
  return {
    mode: 'paper',
    live: false,
    kind: 'simulated',
    status: 'active',
    base_currency: 'USD',
    initial_cash: 10_000,
    broker_connection_id: null,
    trading: 'paper',
    created_at: '2026-09-01T00:00:00Z',
    is_default: false,
    ...over,
  };
}
