import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import type { LatestPrice } from '../../core/live/live-prices.service';
import { LivePricesService } from '../../core/live/live-prices.service';
import { LivePrice, priceAge } from './live-price';

function price(overrides: Partial<LatestPrice> = {}): LatestPrice {
  return {
    ticker: 'UP.US',
    price: 210,
    currency: 'USD',
    state: 'live',
    at: '2026-09-28T14:30:00Z',
    age: 3,
    venue: 'Cboe',
    origin: 'stream',
    change: 0.05,
    close: 200,
    closeOn: '2026-09-25',
    ...overrides,
  };
}

describe('LivePrice (REQ-LEAD-LIVE-5)', () => {
  it('says how old a price is and where it comes from', () => {
    expect(priceAge(price())).toBe('Real time, Cboe only, 3 s ago');
    expect(priceAge(price({ venue: null }))).toBe('Real time, 3 s ago');
    expect(priceAge(price({ venue: null, origin: 'broker' }))).toBe(
      'Real time, your broker, 3 s ago',
    );
    expect(priceAge(price({ state: 'earlier' }))).toMatch(/^Price from \d\d:\d\d, Cboe only$/);
    expect(priceAge(price({ state: 'close', at: '2026-09-25' }))).toMatch(/^Close of .*25/);
  });

  function render(now: LatestPrice | null, inputs: Record<string, unknown> = {}) {
    const watched = vi.fn();
    TestBed.configureTestingModule({
      providers: [
        { provide: LivePricesService, useValue: { watch: watched, of: () => signal(now) } },
      ],
    });
    const fixture = TestBed.createComponent(LivePrice);
    fixture.componentRef.setInput('ticker', 'UP.US');
    for (const [k, v] of Object.entries(inputs)) fixture.componentRef.setInput(k, v);
    fixture.detectChanges();
    expect(watched).toHaveBeenCalledOnce();
    return fixture.nativeElement as HTMLElement;
  }

  it('shows the figure, its change and the words', () => {
    const el = render(price(), { withChange: true });
    expect(el.querySelector('.price')!.textContent).toContain('210.00');
    expect(el.querySelector('.change')!.textContent).toBe('+5.00%');
    expect(el.querySelector('.age')!.getAttribute('data-state')).toBe('live');
  });

  it('leaves the figure to the page, or shows pounds for pence', () => {
    expect(render(price(), { part: 'age' }).querySelector('.price')).toBeNull();
    TestBed.resetTestingModule();
    const el = render(price({ price: 1911, currency: 'GBX' }), { moneyUnit: true });
    expect(el.querySelector('.price')!.textContent).toMatch(/£19\.11/);
  });

  it('shows nothing without a price', () => {
    expect(render(null).textContent!.trim()).toBe('');
  });
});
