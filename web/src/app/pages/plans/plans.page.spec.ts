import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { setTickers } from '../../../testing/ticker-field';
import { PREVIEW_DEBOUNCE_MS } from './plan-preview';
import { PlansPage } from './plans.page';

const PREVIEW = {
  next: {
    due_date: '2026-12-31',
    trade_date: '2026-12-31',
    skipped: false,
    amount: 200,
    currency: 'EUR',
    carried: 0,
    lines: [
      {
        ticker: 'VWCE.XETRA',
        trade_date: '2026-12-31',
        shares: 0,
        money: 200,
        price: 540,
        price_date: '2026-12-30',
        reason: 'one share costs more than the money for it',
        status: 'skipped',
      },
    ],
    estimated_fees: 0,
    fee_share: 0,
    fee_warning: false,
  },
  saving: [{ ticker: 'VWCE.XETRA', price: 540, dates: 3, months: 3, far: false }],
  limits: [
    {
      ticker: 'VWCE.XETRA',
      rule: 'max_weight',
      asked: 3,
      allowed: 2,
      reason: 'no more than 25% in one ticker',
    },
  ],
  buyable: { checked: true, buyable: true, asked: 1, blocked: 0, names: [] },
  problems: [],
};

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
    expect(el.querySelector('#plan-mix-error')!.textContent).toContain('Pick a ticker');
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
      'Pick a ticker in each row, like VWCE.XETRA.',
    );
    http.expectNone((r) => r.method === 'POST');
  });

  it('says before saving how long a dear share needs and which limit cuts it', async () => {
    const el = await render();
    expect(el.textContent).toContain('to see what the first date would buy');
    type(el, '#plan-portfolio', 'pf_1');
    setTickers(fixture, 'plan-ticker-0', ['VWCE.XETRA']);
    await tick(PREVIEW_DEBOUNCE_MS + 20);
    const ask = await nextRequest(http, '/api/plans/preview', 'POST');
    expect(ask.request.body).toMatchObject({ portfolio_id: 'pf_1', acts: 'remind' });
    ask.flush(PREVIEW);
    await tick();
    fixture.detectChanges();
    const said = el.querySelector('app-plan-preview')!.textContent!.replace(/\s+/g, ' ');
    expect(said).toContain('One share of VWCE.XETRA costs');
    expect(said).toContain('saves about 3 months before it buys one');
    expect(said).toContain('cuts VWCE.XETRA from 3 to 2 shares');
    expect(said).toContain('You may buy all of it with real money.');
    http.expectNone((r) => r.url === '/api/plans' && r.method === 'POST'); // nothing saved
  });

  it("offers the broker's own plan first when it fits better, and saves the choice (REQ-LEAD-BUY-9)", async () => {
    const el = await render();
    type(el, '#plan-portfolio', 'pf_1');
    setTickers(fixture, 'plan-ticker-0', ['VWCE.XETRA']);
    await tick(PREVIEW_DEBOUNCE_MS + 20);
    const own_plan = {
      broker: 'Interactive Brokers',
      better: true,
      idle_share: 0.8,
      running: false,
      cadence: 'monthly',
      first_date: '2026-12-31',
      currency: 'EUR',
      min_amount: 10,
      min_currency: 'EUR',
      clients_of: 'Interactive Brokers Ireland',
      lines: [{ ticker: 'VWCE.XETRA', amount: 200, currency: 'EUR', below_minimum: false }],
    };
    (await nextRequest(http, '/api/plans/preview', 'POST')).flush({ ...PREVIEW, own_plan });
    await tick();
    fixture.detectChanges();
    const said = el.querySelector('app-plan-own')!;
    expect(said.textContent).toContain("Your broker's own plan fits this better.");
    expect(said.textContent).toContain('about 80% of each amount would wait');
    expect(said.querySelector('details')!.open).toBe(true);
    said.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click();
    fixture.detectChanges();
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(http, '/api/plans', 'POST');
    expect(req.request.body).toMatchObject({ acts: 'remind', broker_plan: true });
    req.flush({ id: 'pln_1', next: { due_date: '2026-12-31' } });
    await tick();
    http.match('/api/plans/preview').forEach((r) => r.flush(PREVIEW));
  });

  it('offers the three ways to act and starts with a reminder', async () => {
    const el = await render();
    const ways = [...el.querySelectorAll<HTMLInputElement>('input[name="plan-acts"]')];
    expect(ways.map((w) => w.value)).toEqual(['remind', 'ask', 'auto']);
    expect(ways.find((w) => w.checked)!.value).toBe('remind');
    ways[1].click();
    fixture.detectChanges();
    expect(el.textContent).toContain('the money and the buys are pretend');
  });

  it('sends a mix plan that reminds by default, in the portfolio currency', async () => {
    const el = await render();
    setTickers(fixture, 'plan-ticker-0', ['VWCE.XETRA']);
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(http, '/api/plans', 'POST');
    expect(req.request.body).toMatchObject({
      portfolio_id: 'pf_1',
      currency: 'EUR',
      amount: 200,
      cadence: 'monthly',
      acts: 'remind',
      target: { kind: 'mix', weights: { 'VWCE.XETRA': 1 } },
    });
    req.flush({ id: 'pln_1', next: { due_date: '2026-12-31' } });
    await tick();
    expect(TestBed.inject(Router).navigate).toHaveBeenCalledWith(['/plans', 'pln_1']);
  });
});
