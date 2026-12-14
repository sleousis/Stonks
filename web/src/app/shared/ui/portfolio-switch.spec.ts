import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ChangeDetectionStrategy, Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { FillsPage } from '../../pages/orders/fills.page';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { BookStamp } from './book-stamp';
import { SessionStrip } from './session-strip';

const BOOKS = [
  book({ id: 'pf_1', name: 'Main', is_default: true }),
  book({ id: 'pf_2', name: 'Real money', trading: 'live' }),
];

const fill = (ticker: string) => ({
  mode: 'paper',
  live: false,
  id: 1,
  order_client_id: `c:${ticker}`,
  ticker,
  side: 'buy',
  quantity: 10,
  price: 100,
  fee: 0,
  tick_id: null,
  filled_at: '2026-09-25T20:46:00Z',
});

/** The shell's rail with its picker, a page's mode stamp, and a page of figures. */
@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [SessionStrip, BookStamp, FillsPage],
  template: `<app-session-strip /><app-book-stamp class="stamp" /><app-fills-page />`,
})
class Frame {}

describe('switching the portfolio (REQ-UX-SHELL-14)', () => {
  let http: HttpTestingController;

  /** A fresh tab: new services, the same browser storage. */
  async function openTab() {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const signedIn = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await signedIn;
    const fixture = TestBed.createComponent(Frame);
    /** Answers everything but the fills, which the test answers itself. */
    const settle = async () => {
      for (let i = 0; i < 6; i++) {
        fixture.detectChanges();
        await tick(1);
        for (const r of http.match((q) => !q.url.startsWith('/api/orders/fills'))) {
          if (r.cancelled) continue;
          if (r.request.url.split('?')[0] === '/api/portfolios') r.flush(page(BOOKS));
          else r.flush({ title: 'x', status: 404 }, { status: 404, statusText: 'x' });
        }
      }
    };
    await settle();
    return { el: fixture.nativeElement as HTMLElement, settle };
  }

  const fills = () => http.match((q) => q.url.startsWith('/api/orders/fills'));

  beforeEach(() => localStorage.clear());
  afterEach(() => localStorage.clear());

  it('moves the rail, the stamp and the figures together, and keeps the choice', async () => {
    const { el, settle } = await openTab();
    fills()
      .filter((r) => !r.cancelled)
      .at(-1)!
      .flush(page([fill('OLD.US')]));
    await settle();
    expect(el.querySelector('.stamp')!.textContent).toContain('PAPER');
    expect(el.textContent).toContain('OLD');

    const select = el.querySelector<HTMLSelectElement>('app-session-strip select')!;
    select.value = 'pf_2';
    select.dispatchEvent(new Event('change'));
    await settle();
    // At once: the rail, the stamp, and no figure of the old portfolio left.
    expect(el.querySelector('app-session-strip app-mode-stamp')!.textContent).toContain('LIVE');
    expect(el.querySelector('.stamp')!.textContent).toContain('LIVE');
    expect(el.textContent).not.toContain('OLD');
    const [asked] = fills().filter((r) => !r.cancelled);
    expect(asked.request.urlWithParams).toContain('portfolio_id=pf_2');
    asked.flush(page([fill('NEW.US')]));
    await settle();
    expect(el.textContent).toContain('NEW');

    // A reload, or another tab after its reload, opens on the same portfolio.
    const again = await openTab();
    expect(TestBed.inject(PortfolioContextService).selectedId()).toBe('pf_2');
    expect(again.el.querySelector('.stamp')!.textContent).toContain('LIVE');
    expect(fills().at(-1)!.request.urlWithParams).toContain('portfolio_id=pf_2');
  });
});
