import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { DowntimeHoldView, DowntimeView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { DowntimePanel, changeText, missedText } from './downtime-panel';

const PAPER = book({ id: 'pf_1', name: 'Practice' });
const LIVE = book({ id: 'pf_2', name: 'Savings', kind: 'broker', trading: 'live' });

const HOLD: DowntimeHoldView = {
  id: 7,
  off_from: '2026-12-11T22:00:00Z',
  off_until: '2026-12-15T12:00:00Z',
  sessions: 1,
  changes: [
    {
      kind: 'fill',
      ticker: 'AAPL.US',
      side: 'sell',
      quantity: 10,
      price: 95.5,
      protective: true,
      state: null,
      at: '2026-12-14T15:00:00+00:00',
    },
    {
      kind: 'stop_ended',
      ticker: 'MSFT.US',
      side: 'sell',
      quantity: 5,
      price: null,
      protective: false,
      state: 'expired',
      at: '2026-12-14T21:00:00+00:00',
    },
  ],
  opened_at: '2026-12-15T21:30:00Z',
  confirmed_at: null,
  confirmed_by: null,
};

const WAITING: DowntimeView = { portfolio_id: 'pf_2', holding: true, holds: [HOLD] };
const DONE: DowntimeView = {
  portfolio_id: 'pf_2',
  holding: false,
  holds: [{ ...HOLD, confirmed_at: '2026-12-15T22:00:00Z', confirmed_by: 'user:u1' }],
};

/** REQ-EXEC-DOWN-6: after time off, new buys wait for the owner. */
describe('DowntimePanel', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(books = [PAPER, LIVE], answer: DowntimeView | null = WAITING) {
    const loaded = TestBed.inject(PortfolioContextService).load();
    (await nextRequest(http, '/api/portfolios')).flush(page(books));
    await loaded;
    const fixture = TestBed.createComponent(DowntimePanel);
    fixture.detectChanges();
    if (books.includes(LIVE)) {
      const req = await nextRequest(http, '/api/portfolios/pf_2/live/downtime');
      if (answer) req.flush(answer);
      else req.flush({ detail: 'down' }, { status: 500, statusText: 'Server Error' });
    }
    await tick();
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('lists what changed and lets the owner confirm', async () => {
    const { fixture, el } = await render();
    expect(el.querySelector('[data-testid="downtime-pf_1"]')).toBeNull();
    const box = el.querySelector('[data-testid="downtime-pf_2"]')!;
    expect(box.textContent).toContain('Stonks was off for 1 full trading day.');
    expect(box.textContent).toContain('Sales still go out.');
    const rows = [...box.querySelectorAll('li')];
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain('Its stop sold 10 AAPL.US at 95.5.');
    expect(rows[1].textContent).toContain('The stop on MSFT.US ended at your broker.');

    (box.querySelector('button') as HTMLButtonElement).click();
    const confirm = await nextRequest(http, '/api/portfolios/pf_2/live/downtime/7/confirm', 'POST');
    expect(confirm.request.method).toBe('POST');
    confirm.flush(DONE);
    (await nextRequest(http, '/api/portfolios/pf_2/live/downtime')).flush(DONE);
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('section')).toBeNull();
  });

  it('says so when a confirmation fails, and keeps the hold', async () => {
    const { fixture, el } = await render();
    (el.querySelector('[data-testid="downtime-pf_2"] button') as HTMLButtonElement).click();
    (await nextRequest(http, '/api/portfolios/pf_2/live/downtime/7/confirm', 'POST')).flush(
      { detail: 'refused', code: 'conflict' },
      { status: 409, statusText: 'Conflict' },
    );
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('did not go through');
    expect(el.querySelector('[data-testid="downtime-pf_2"]')).not.toBeNull();
  });

  it('shows nothing when no real-money portfolio waits', async () => {
    expect((await render([PAPER])).el.querySelector('section')).toBeNull();
  });

  it('shows nothing once every hold is confirmed', async () => {
    expect((await render([LIVE], DONE)).el.querySelector('section')).toBeNull();
  });

  it('words each change and the time off', () => {
    expect(missedText(3)).toBe('Stonks was off for 3 full trading days.');
    expect(changeText({ ...HOLD.changes[0], protective: false })).toBe('Sold 10 AAPL.US at 95.5.');
    expect(changeText({ ...HOLD.changes[0], side: 'buy' })).toBe(
      'Its stop bought back 10 AAPL.US at 95.5.',
    );
  });
});
