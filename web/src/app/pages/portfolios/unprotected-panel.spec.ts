import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { LiveStopsView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { ETORO_STOP_NOTE, book } from '../../../testing/portfolio-fixtures';
import { UnprotectedPanel, bareQuantity, reasonText } from './unprotected-panel';

const PAPER = book({ id: 'pf_1', name: 'Practice' });
const LIVE = book({ id: 'pf_2', name: 'Savings', kind: 'broker', trading: 'live' });

const STOPS: LiveStopsView = {
  portfolio_id: 'pf_2',
  mode: 'auto',
  live: true,
  real_money: true,
  stops_on: true,
  broker: 'Interactive Brokers',
  broker_holds_stops: true,
  stop_note: null,
  stops_required: false,
  accepted_at: null,
  unprotected: [
    {
      ticker: 'AAPL.US',
      holder: 'strategy',
      quantity: 10,
      covered: 4,
      share_of_portfolio: 0.123,
      reason: 'partial',
      detail: null,
      since: '2026-12-07T15:30:00Z',
    },
    {
      ticker: 'MSFT.US',
      holder: 'strategy',
      quantity: -3,
      covered: 0,
      share_of_portfolio: null,
      reason: 'refused',
      detail: 'Price too far.',
      since: null,
    },
  ],
};

/** REQ-EXEC-DOWN-3: real-money positions with no stop, their share and why. */
describe('UnprotectedPanel', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(books = [PAPER, LIVE], answer: LiveStopsView | null = STOPS) {
    const loaded = TestBed.inject(PortfolioContextService).load();
    (await nextRequest(http, '/api/portfolios')).flush(page(books));
    await loaded;
    const fixture = TestBed.createComponent(UnprotectedPanel);
    fixture.detectChanges();
    if (books.includes(LIVE)) {
      const req = await nextRequest(http, '/api/portfolios/pf_2/live/stops');
      if (answer) req.flush(answer);
      else req.flush({ detail: 'down' }, { status: 500, statusText: 'Server Error' });
    }
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('lists each position of a real-money portfolio with its share and reason', async () => {
    const el = await render();
    expect(el.querySelector('[data-testid="unprotected-pf_1"]')).toBeNull();
    const rows = [...el.querySelectorAll('[data-testid="unprotected-pf_2"] li')];
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain('AAPL.US');
    expect(rows[0].textContent).toContain('6 with no stop');
    expect(rows[0].textContent).toContain('12.3% of the portfolio');
    expect(rows[0].textContent).toContain('covers only part of it');
    expect(rows[1].textContent).toContain('Share not known');
    expect(rows[1].textContent).toContain('The broker refused its stop. Price too far.');
    expect(el.querySelector('a')?.getAttribute('href')).toBe('/going-live?portfolio=pf_2#stops');
  });

  it('says so when every position has a stop', async () => {
    const el = await render([LIVE], { ...STOPS, unprotected: [] });
    expect(el.textContent).toContain('Every position has a stop the broker confirmed.');
  });

  it('shows nothing without a real-money portfolio', async () => {
    const el = await render([PAPER]);
    expect(el.querySelector('section')).toBeNull();
  });

  it('never reads a failed load as protected', async () => {
    const el = await render([LIVE], null);
    expect(el.textContent).toContain('Could not load the stops of this portfolio');
    expect(el.textContent).not.toContain('Every position has a stop');
  });

  it('counts what no stop covers', () => {
    expect(bareQuantity({ quantity: -3, covered: 1 })).toBe(2);
    expect(reasonText({ reason: 'stops_off', detail: null })).toBe('Protective stops are off.');
  });

  it('names the broker that cannot hold a stop, and never promises one (REQ-EXEC-DOWN-10)', () => {
    const text = reasonText({ reason: 'broker_cannot', detail: ETORO_STOP_NOTE });
    expect(text).toBe(`${ETORO_STOP_NOTE}.`);
  });
});
