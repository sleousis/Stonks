import {
  Injector,
  createEnvironmentInjector,
  EnvironmentInjector,
  runInInjectionContext,
  signal,
} from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { LivePricesApi } from '../../api/live-prices.service';
import type { LatestPriceView, LatestPricesView, LivePriceView } from '../../api/models';
import { tick } from '../../../testing/http';
import { ConsoleEventsService } from './console-events.service';
import { LivePricesService, inMoneyUnit, latestPrice } from './live-prices.service';

const NOW = Date.parse('2026-09-28T14:30:00Z');

function row(overrides: Partial<LatestPriceView> = {}): LatestPriceView {
  return {
    ticker: 'UP.US',
    currency: 'USD',
    close: 200,
    close_on: '2026-09-25',
    market_open: true,
    live: null,
    ...overrides,
  };
}

function live(secondsAgo: number, overrides: Partial<LivePriceView> = {}): LivePriceView {
  return {
    ticker: 'UP.US',
    price: 210,
    at: new Date(NOW - secondsAgo * 1000).toISOString(),
    origin: 'stream',
    venue: 'Cboe',
    ...overrides,
  };
}

describe('latestPrice (REQ-LEAD-LIVE-5)', () => {
  it('is live for less than a minute in market hours', () => {
    const p = latestPrice(row({ live: live(3) }), NOW, 60)!;
    expect(p).toMatchObject({ state: 'live', price: 210, age: 3, venue: 'Cboe' });
    expect(p.change).toBeCloseTo(0.05);
    expect(latestPrice(row({ live: live(59) }), NOW, 60)!.state).toBe('live');
    expect(latestPrice(row({ live: live(60) }), NOW, 60)!.state).toBe('earlier');
  });

  it('is never live while the market is closed', () => {
    const p = latestPrice(row({ live: live(3), market_open: false }), NOW, 60)!;
    expect(p.state).toBe('earlier');
  });

  it('is the close once the day has one, and without a live price', () => {
    for (const r of [row(), row({ live: live(3), close_on: '2026-09-28' })]) {
      expect(latestPrice(r, NOW, 60)).toMatchObject({ state: 'close', price: 200, change: null });
    }
    expect(latestPrice(row({ close: null, close_on: null }), NOW, 60)).toBeNull();
  });

  it('turns pence into pounds beside amounts of money', () => {
    expect(inMoneyUnit(1911, 'GBX')).toEqual([19.11, 'GBP']);
    expect(inMoneyUnit(210, 'USD')).toEqual([210, 'USD']);
    expect(inMoneyUnit(210, null)).toEqual([210, null]);
  });
});

describe('LivePricesService', () => {
  let told: ((prices: readonly LivePriceView[]) => void) | null = null;
  const latest = vi.fn<(tickers: readonly string[]) => Promise<LatestPricesView>>();
  let service: LivePricesService;

  beforeEach(() => {
    latest.mockReset();
    latest.mockImplementation(async (tickers) => ({
      server_time: new Date().toISOString(),
      available: true,
      live_seconds: 60,
      prices: tickers.map((ticker) => row({ ticker })),
    }));
    TestBed.configureTestingModule({
      providers: [
        { provide: LivePricesApi, useValue: { latest } },
        {
          provide: ConsoleEventsService,
          useValue: { connected: signal(true), onPrices: (fn: typeof told) => (told = fn) },
        },
      ],
    });
    service = TestBed.inject(LivePricesService);
  });

  function page(...tickers: string[]) {
    const injector = createEnvironmentInjector([], TestBed.inject(EnvironmentInjector));
    runInInjectionContext(injector.get(Injector), () => service.watch(signal(tickers)));
    TestBed.tick();
    return injector;
  }

  it('asks once for everything a page shows', async () => {
    page('up.us');
    page('UP.US', 'FLAT.US');
    await tick(350);
    expect(latest.mock.calls).toEqual([[['UP.US', 'FLAT.US']]]);
    expect(service.price('UP.US')).toMatchObject({ state: 'close', price: 200 });
  });

  it('takes what moves from the event stream, the newest only', async () => {
    page('UP.US');
    await tick(350);
    const at = (ago: number) => new Date(Date.now() - ago).toISOString();
    told!([
      { ticker: 'UP.US', price: 211, at: at(1000), origin: 'stream', venue: 'Cboe' },
      { ticker: 'OTHER.US', price: 1, at: at(1000), origin: 'stream', venue: 'Cboe' },
    ]);
    expect(service.price('UP.US')).toMatchObject({ state: 'live', price: 211 });
    expect(service.price('OTHER.US')).toBeNull();
    told!([{ ticker: 'UP.US', price: 190, at: at(9000), origin: 'stream', venue: 'Cboe' }]);
    expect(service.price('UP.US')!.price).toBe(211);
  });

  it('keeps the page as it is when the read fails, and stops with the last page', async () => {
    latest.mockRejectedValueOnce(new Error('down'));
    const open = page('UP.US');
    await tick(350);
    expect(service.price('UP.US')).toBeNull();
    open.destroy();
    page('UP.US').destroy();
    await tick(350);
    expect(latest).toHaveBeenCalledTimes(1);
  });
});
