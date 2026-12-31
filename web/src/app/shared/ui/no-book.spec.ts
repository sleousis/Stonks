import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import type { Type } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { InsightsPage } from '../../pages/insights/insights.page';
import { JournalPage } from '../../pages/journal/journal.page';
import { RiskPage } from '../../pages/insights/risk.page';
import { OrdersPage } from '../../pages/orders/orders.page';
import { provideFakeChart } from '../../../testing/fake-chart';
import { nextRequest, page, tick } from '../../../testing/http';
import { NoBook, bookState } from './no-book';

describe('money pages with no portfolio (UX-13)', () => {
  let http: HttpTestingController;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        provideFakeChart(),
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const ctx = TestBed.inject(PortfolioContextService);
    const loading = ctx.load();
    (await nextRequest(http, '/api/portfolios')).flush(page([]));
    await loading;
  });

  /** Reads of one portfolio: its value, P&L, insights, risk, orders and costs. */
  const bookRead = (url: string) =>
    /^\/api\/(portfolio(\/|$)|pnl|insights(\/|$)|risk\/(live|snapshots)|tca|orders)/.test(url);

  async function render(page: Type<unknown>) {
    const fixture = TestBed.createComponent(page);
    fixture.detectChanges();
    for (let i = 0; i < 4; i++) {
      await tick(5);
      fixture.detectChanges();
    }
    const asked = http.match(() => true);
    const urls = asked.map((r) => r.request.url.split('?')[0]);
    // Anything else the page asks (runs, health, limits) is not about a book.
    for (const r of asked) r.flush({}, { status: 404, statusText: 'Not found' });
    await tick(5);
    return { el: fixture.nativeElement as HTMLElement, urls };
  }

  for (const [name, component] of [
    ['Insights', InsightsPage],
    ['Risk', RiskPage],
    ['Journal', JournalPage],
    ['Orders', OrdersPage],
  ] as const) {
    it(`${name} shows one action to open a paper portfolio and asks for no portfolio`, async () => {
      const { el, urls } = await render(component);
      expect(urls.filter(bookRead)).toEqual([]);
      const empty = el.querySelector('app-no-book');
      expect(empty?.textContent).toContain('No portfolio yet');
      const links = [...empty!.querySelectorAll('a')];
      expect(links.map((a) => a.textContent?.trim())).toEqual(['Open a paper portfolio']);
      expect(links[0].getAttribute('href')).toBe('/welcome?step=portfolio');
      expect(el.textContent).not.toMatch(/ask your admin/i);
    });
  }

  it('reads as pending while the list loads and ready when it has a book', () => {
    const ctx = {
      state: () => 'loading',
      askedBefore: () => false,
      noBook: () => false,
    } as unknown as PortfolioContextService;
    expect(bookState(ctx)).toBe('pending');
    const again = { state: () => 'loading', askedBefore: () => true, noBook: () => false };
    expect(bookState(again as never)).toBe('ready');
    expect(bookState({ state: () => 'ready', noBook: () => false } as never)).toBe('ready');
    expect(bookState({ state: () => 'idle', noBook: () => false } as never)).toBe('ready');
    expect(bookState({ state: () => 'ready', noBook: () => true } as never)).toBe('none');
  });
});

describe('a page that needs the portfolio list (WCAG 4.1.3: never an endless wait)', () => {
  const ctx = (state: string, askedBefore: boolean, noBook = false) =>
    ({ state: () => state, askedBefore: () => askedBefore, noBook: () => noBook }) as never;

  it('says failed when there is no list, also while it is asked again', () => {
    const state = (c: never) => bookState(c, { needsList: true });
    expect(state(ctx('loading', false))).toBe('pending');
    expect(state(ctx('failed', true))).toBe('failed');
    expect(state(ctx('loading', true))).toBe('failed');
    expect(state(ctx('ready', true))).toBe('ready');
    expect(state(ctx('ready', false, true))).toBe('none');
    // An old server without the list, or a page test that asked for nothing.
    expect(state(ctx('missing', true))).toBe('ready');
    expect(state(ctx('idle', false))).toBe('ready');
    // A page that reads the default portfolio goes on as before.
    expect(bookState(ctx('failed', true))).toBe('ready');
  });

  it('shows the reason and reads the list again on Try again', async () => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    const http = TestBed.inject(HttpTestingController);
    const service = TestBed.inject(PortfolioContextService);
    const loading = service.load();
    (await nextRequest(http, '/api/portfolios')).flush(
      { title: 'Down', detail: 'The server is restarting.', status: 503 },
      { status: 503, statusText: 'x' },
    );
    await loading;
    expect(service.error()).toBeTruthy();

    const fixture = TestBed.createComponent(NoBook);
    fixture.componentRef.setInput('state', 'failed');
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('[role="alert"]')?.textContent).toContain(
      'Could not load your portfolios',
    );
    expect(el.textContent).not.toContain('No portfolio yet');

    el.querySelector('button')!.click();
    (await nextRequest(http, '/api/portfolios')).flush(page([]));
    await tick(5);
    expect(service.state()).toBe('ready');
    expect(service.error()).toBeNull();
  });
});
