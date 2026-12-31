import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { PortfolioView, PositionView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { activeLanguage } from '../../core/i18n/language';
import { loadGreek } from '../../core/i18n/translate';
import { nextRequest, page, tick } from '../../../testing/http';
import { latest, showLatestPrices } from '../../../testing/live-prices';
import { book } from '../../../testing/portfolio-fixtures';
import { HoldingsSection } from './holdings-section';
import { HomeStore } from './home-store';

function position(overrides: Partial<PositionView>): PositionView {
  return {
    ticker: 'AAPL.US',
    quantity: 1,
    price: 100,
    price_date: '2026-09-25',
    market_value: 100,
    weight: 0.1,
    ...overrides,
  };
}

function portfolio(positions: PositionView[], extra: Partial<PortfolioView> = {}): PortfolioView {
  return {
    data_as_of: null,
    mode: 'paper',
    live: false,
    taken_at: '2026-09-25T21:00:00Z',
    tick_id: 't1',
    cash: 0,
    positions,
    positions_value: 0,
    total_value: 0,
    snapshot_total_value: 0,
    ...extra,
  };
}

describe('HoldingsSection', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting(), HomeStore],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(view: PortfolioView) {
    const fixture = TestBed.createComponent(HoldingsSection);
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios')).flush(page([book({ id: 'pf_1', name: 'Main' })]));
    (await nextRequest(http, '/api/portfolio')).flush(view);
    (await nextRequest(http, '/api/pnl')).flush({ strategy_id: null, rows: [] });
    await tick(2);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('keeps a name that no longer trades at its last price, with the day', async () => {
    const top = Array.from({ length: 8 }, (_, i) =>
      position({ ticker: `T${i}.US`, market_value: 1000 - i, price_date: '2026-09-28' }),
    );
    const el = await render(
      portfolio([
        ...top,
        position({ ticker: 'SMALL.US', market_value: 2, price_date: '2026-09-28' }),
        // smaller than the eight shown, and still listed
        position({
          ticker: 'GONE.US',
          market_value: 1,
          price: 12.5,
          currency: 'USD',
          price_date: '2026-09-11',
          not_trading: 'taken_over',
        }),
      ]),
    );
    const rows = [...el.querySelectorAll('.holdings li')];
    expect(rows.length).toBe(9);
    const gone = rows[8].querySelector('.gone')!;
    expect(gone.textContent).toContain('No longer trading');
    expect(gone.textContent).toMatch(/Last price\s+\$12\.50, .*2026/);
    expect(el.querySelectorAll('.gone').length).toBe(1);
    // its old day is its own: the date under the list covers the others
    expect(el.querySelector('app-as-of')?.textContent).not.toMatch(/11/);
    expect(el.querySelector('.more')?.textContent).toContain('1 more');
  });

  it('lists the biggest holding first, with a weight bar and the count', async () => {
    const el = await render(
      portfolio([
        position({ ticker: 'AAPL.US', market_value: 100, weight: 0.1 }),
        position({ ticker: 'MSFT.US', market_value: 300, weight: 0.3, unrealized_pnl_pct: 0.02 }),
      ]),
    );
    expect([...el.querySelectorAll('.ticker')].map((t) => t.textContent)).toEqual([
      'MSFT.US',
      'AAPL.US',
    ]);
    expect(el.querySelector('h2')?.textContent).toContain('Holdings');
    expect(el.querySelector('.count')?.textContent).toBe('2');
    expect(el.querySelector('.pnl')?.classList).toContain('gain');
    const bars = [...el.querySelectorAll<HTMLElement>('.bar')].map((b) =>
      parseFloat(b.style.width),
    );
    expect(bars[0]).toBeCloseTo(4.5);
    expect(bars[1]).toBeCloseTo(1.5);
  });

  it('marks the part below one share that only the broker sells (REQ-LEAD-BUY-10)', async () => {
    const el = await render(
      portfolio([
        position({ ticker: 'SXR8.XETRA', quantity: 3.3512, sell_at_broker: 0.3512 }),
        position({ ticker: 'MSFT.US', quantity: 2 }),
      ]),
    );
    const [part, whole] = [...el.querySelectorAll('.holdings li')].map((r) => r.textContent!);
    expect(part).toContain('3.3512 shares');
    expect(part).toContain('Sell this part at your broker: 0.3512');
    expect(whole).not.toContain('Sell this part');
  });

  it('rounds paper shares to two decimals (NB-14)', async () => {
    const el = await render(portfolio([position({ quantity: 139.9214, market_value: 139.92 })]));
    expect(el.querySelector('.qty')?.textContent).toBe('139.92 shares');
  });

  it('says one share, not one shares', async () => {
    const el = await render(portfolio([position({ quantity: 1 })]));
    expect(el.querySelector('.qty')?.textContent).toBe('1 share');
  });

  it('counts the shares in Greek in a Greek console', async () => {
    const before = activeLanguage();
    await loadGreek();
    activeLanguage.set('el');
    try {
      const el = await render(portfolio([position({ quantity: 12, market_value: 120 })]));
      expect(el.querySelector('.qty')?.textContent).toBe('12 μετοχές');
    } finally {
      activeLanguage.set(before);
    }
  });

  it('shows each holding in its own currency', async () => {
    const el = await render(
      portfolio([position({ ticker: 'SAP.XETRA', market_value: 300, currency: 'EUR' })], {
        currency: 'EUR',
      }),
    );
    expect(el.textContent).toContain('€300.00');
    expect(el.textContent).not.toContain('$300.00');
  });

  it('says how holdings arrive when there are none', async () => {
    const el = await render(portfolio([]));
    expect(el.textContent).toContain('No holdings yet');
  });

  it('shows the latest price with its age, and the close where there is none (REQ-LEAD-LIVE-5)', async () => {
    showLatestPrices(latest(), latest({ ticker: 'VOD.LSE', price: 7250, currency: 'GBX' }));
    const el = await render(
      portfolio([
        position({ ticker: 'AAPL.US', market_value: 300 }),
        position({ ticker: 'VOD.LSE', market_value: 200, currency: 'GBP' }),
        position({ ticker: 'MSFT.US', market_value: 100 }),
      ]),
    );
    const last = [...el.querySelectorAll('.last')].map((x) => x.textContent?.replace(/\s+/g, ' '));
    expect(last.find((x) => x?.includes('$105.00'))).toContain('Real time, Cboe only, 3 s ago');
    // Pence on the market, pounds beside the pounds the holding is worth.
    expect(last.some((x) => x?.includes('£72.50'))).toBe(true);
    expect(el.querySelectorAll('.last app-live-price .age')).toHaveLength(2);
    // The value stays the closing one.
    expect(el.textContent).toContain('300.00');
  });
});
