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

  async function render(
    portfolios: object[] = [PORTFOLIO],
    follows: object[] = [],
    plans: object[] = [],
  ) {
    fixture = TestBed.createComponent(PlansPage);
    fixture.detectChanges();
    (await nextRequest(http, '/api/plans')).flush(page(plans));
    (await nextRequest(http, '/api/portfolios')).flush(page(portfolios));
    (await nextRequest(http, '/api/subscriptions')).flush(page(follows));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function type(el: HTMLElement, selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement | HTMLSelectElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event(input.tagName === 'SELECT' ? 'change' : 'input'));
  }

  function submit(el: HTMLElement) {
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
  }

  it('picks your only portfolio, with its currency', async () => {
    const el = await render([{ ...PORTFOLIO, base_currency: 'usd' }]);
    expect(el.querySelector<HTMLSelectElement>('#plan-portfolio')!.value).toBe('pf_1');
    expect(el.querySelector<HTMLInputElement>('#plan-currency')!.value).toBe('USD');
  });

  it('says what the portfolio cannot do together with the rest, before asking the server', async () => {
    const el = await render(
      [PORTFOLIO],
      [{ id: 's1', portfolio_id: 'pf_1', strategy_id: 'm', mode: 'paper', enabled: true }],
    );
    submit(el);
    expect(el.querySelector('#plan-portfolio-error')!.textContent).toContain(
      'follows a strategy that trades',
    );
    expect(el.querySelector('#plan-mix-error')!.textContent).toContain('Type a ticker');
    http.expectNone((r) => r.method === 'POST');
  });

  it('shows the empty state and asks for a portfolio before saving', async () => {
    const el = await render([PORTFOLIO, { ...PORTFOLIO, id: 'pf_2', name: 'Other' }]);
    expect(el.textContent).toContain('No plans yet');
    type(el, '#plan-amount', '0');
    type(el, '#plan-first', '');
    submit(el);
    // Every problem at once, each next to its field.
    expect(el.textContent).toContain('Pick the portfolio the money goes into.');
    expect(el.textContent).toContain('Type an amount above zero.');
    expect(el.textContent).toContain('Pick the first date.');
    expect(el.querySelector('#plan-mix-error')!.textContent).toBe(
      'Type a ticker in each row, like VWCE.XETRA.',
    );
    http.expectNone((r) => r.method === 'POST');
  });

  it('sends a mix plan that reminds by default, in the portfolio currency', async () => {
    const el = await render();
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
