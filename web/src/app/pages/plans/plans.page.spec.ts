import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { PlansPage } from './plans.page';

const PORTFOLIO = {
  id: 'pf_1',
  name: 'Savings',
  base_currency: 'eur',
  kind: 'simulated',
  mode: 'paper',
  live: false,
  status: 'active',
  broker_connection_id: null,
  initial_cash: 0,
  created_at: '2026-03-01T10:00:00Z',
};

describe('PlansPage', () => {
  let fixture: ComponentFixture<PlansPage>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
  });

  afterEach(() => http.verify());

  async function render() {
    fixture = TestBed.createComponent(PlansPage);
    fixture.detectChanges();
    (await nextRequest(http, '/api/plans')).flush(page([]));
    (await nextRequest(http, '/api/portfolios')).flush(page([PORTFOLIO]));
    (await nextRequest(http, '/api/subscriptions')).flush(page([]));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function type(el: HTMLElement, selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement | HTMLSelectElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event(input.tagName === 'SELECT' ? 'change' : 'input'));
  }

  it('shows the empty state and asks for a portfolio before saving', async () => {
    const el = await render();
    expect(el.textContent).toContain('No plans yet');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    expect(el.textContent).toContain('Pick the portfolio the money goes into.');
    http.expectNone((r) => r.method === 'POST');
  });

  it('sends a mix plan that reminds by default, in the portfolio currency', async () => {
    const el = await render();
    type(el, '#plan-portfolio', 'pf_1');
    fixture.detectChanges();
    const tickers = el.querySelectorAll<HTMLInputElement>('.mix-row input');
    tickers[0].value = 'vwce.xetra';
    tickers[0].dispatchEvent(new Event('input'));
    fixture.detectChanges();
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(http, '/api/plans', 'POST');
    expect(req.request.body).toMatchObject({
      portfolio_id: 'pf_1',
      currency: 'EUR',
      amount: 200,
      cadence: 'monthly',
      runs_as: 'remind',
      target: { kind: 'mix', weights: { 'VWCE.XETRA': 1 } },
    });
    req.flush({ id: 'pln_1', next: { due_date: '2026-12-31' } });
    await tick();
    expect(TestBed.inject(Router).navigate).toHaveBeenCalledWith(['/plans', 'pln_1']);
  });
});
