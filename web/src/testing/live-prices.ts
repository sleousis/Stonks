import { computed } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { type LatestPrice, LivePricesService } from '../app/core/live/live-prices.service';

/** A price of three seconds ago, 5% above a close of 100 dollars. */
export function latest(overrides: Partial<LatestPrice> = {}): LatestPrice {
  return {
    ticker: 'AAPL.US',
    price: 105,
    currency: 'USD',
    state: 'live',
    at: '2026-12-11T15:31:00Z',
    age: 3,
    venue: 'Cboe',
    origin: 'stream',
    change: 0.05,
    close: 100,
    closeOn: '2026-12-10',
    ...overrides,
  };
}

/** Fixed latest prices for a page's spec, without the shared requests. */
export function showLatestPrices(...prices: LatestPrice[]): void {
  const service = TestBed.inject(LivePricesService);
  const price = (ticker: string) => prices.find((p) => p.ticker === ticker) ?? null;
  vi.spyOn(service, 'watch').mockImplementation(() => undefined);
  vi.spyOn(service, 'price').mockImplementation(price);
  vi.spyOn(service, 'of').mockImplementation((ticker) => computed(() => price(ticker())));
}
