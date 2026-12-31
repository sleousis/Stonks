import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { TicketCountService } from '../../core/tickets/ticket-count.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { provideFakeTax } from '../../../testing/fake-tax';
import { nextRequest, page, tick } from '../../../testing/http';
import { TicketsPage } from './tickets.page';

const PENDING = {
  mode: 'paper',
  live: false,
  id: 'od_1',
  portfolio_id: 'pf_1',
  ticker: 'AAA.US',
  side: 'buy',
  quantity: 5,
  order_type: 'market',
  reference_price: 25,
  notional: 125,
  reason: 'momentum turned up',
  source: 'assistant',
  status: 'pending',
  created_at: '2026-09-27T10:00:00Z',
  expires_at: '2026-09-28T10:00:00Z',
};

/** Approvals reads two lists: one that failed or is slow never reads as "nothing waits". */
describe('TicketsPage when one of its two reads is missing', () => {
  let fixture: ComponentFixture<TicketsPage>;
  let el: HTMLElement;
  let http: HttpTestingController;
  let count: TicketCountService;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting(), provideFakeTax()],
    });
    http = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush({ ...TRADER, via: 'session' });
    await loading;
    count = TestBed.inject(TicketCountService);
    // The menu knows of one suggested order before the page opens.
    count.set(0, 1);
    fixture = TestBed.createComponent(TicketsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/tickets')).flush(page([]));
    await settle();
  });

  afterEach(() => http.verify());

  async function settle(): Promise<void> {
    await tick();
    fixture.detectChanges();
  }

  it('says nothing about what waits while the suggested orders load', async () => {
    expect(el.textContent).not.toContain('Nothing waits for you');
    expect(count.waiting()).toBe(1);
    (await nextRequest(http, '/api/orders/drafts')).flush(page([]));
    await settle();
    expect(el.textContent).toContain('Nothing waits for you');
    expect(count.waiting()).toBe(0);
  });

  it('says the suggested orders could not load, keeps the badge and offers a retry', async () => {
    (await nextRequest(http, '/api/orders/drafts')).flush(
      { title: 'x', status: 503, detail: 'The database is busy.' },
      { status: 503, statusText: 'Unavailable' },
    );
    await settle();
    expect(el.textContent).not.toContain('Nothing waits for you');
    expect(count.waiting()).toBe(1);
    const error = el.querySelector('app-error-state')!;
    expect(error.textContent).toContain('Could not load your suggested orders');
    error.querySelector('button')!.click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/orders/drafts')).flush(page([PENDING]));
    await settle();
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(el.textContent).toContain('1 order waits for you');
    expect(el.textContent).toContain('AAA.US');
  });
});
