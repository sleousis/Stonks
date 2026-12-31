import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { CashFlowView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { CashFlowsPage, paidText, signedAmount } from './cash-flows.page';
import { INSIGHTS } from './insights.fixtures';

const FLOWS: CashFlowView[] = [
  {
    id: 1,
    portfolio_id: 'pf_1',
    flow_date: '2026-09-01',
    kind: 'deposit',
    amount: 5000,
    currency: 'USD',
    source: 'manual',
    note: 'Top up',
  },
  {
    id: null,
    portfolio_id: 'pf_1',
    flow_date: '2026-09-10',
    kind: 'withdrawal',
    amount: 250,
    currency: 'USD',
    source: 'broker',
  },
];

describe('CashFlowsPage', () => {
  let fixture: ComponentFixture<CashFlowsPage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;
  let allowed: boolean;
  let state: 'ready' | 'failed';
  const current = signal(book({ id: 'pf_1', name: 'Main', is_default: true }));

  beforeEach(() => {
    allowed = true;
    state = 'ready';
    confirm = vi.fn().mockResolvedValue(true);
    current.set(book({ id: 'pf_1', name: 'Main', is_default: true }));
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: PortfolioContextService,
          useValue: {
            selectedId: () => 'pf_1',
            current,
            live: () => false,
            state: () => state,
            askedBefore: () => true,
            error: () => new Error('down'),
            load: () => Promise.resolve(),
            noBook: () => false,
            query: () => ({ portfolio_id: 'pf_1' }),
          },
        },
        {
          provide: SessionService,
          useValue: { can: () => allowed, whyNot: () => null, csrfToken: () => null },
        },
        { provide: ConfirmService, useValue: { confirm } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  function respond(req: TestRequest, flows = FLOWS): void {
    const path = new URL(req.request.urlWithParams, 'http://x').pathname;
    if (path === '/api/insights') return req.flush(INSIGHTS);
    if (path === '/api/portfolios/pf_1/cash-flows') return req.flush(page(flows));
    throw new Error(`unexpected ${path}`);
  }

  async function flushAll(flows = FLOWS): Promise<void> {
    for (let i = 0; i < 5; i++) {
      http.match((r) => r.method === 'GET').forEach((r) => respond(r, flows));
      await tick(5);
      fixture.detectChanges();
    }
  }

  async function render(flows = FLOWS): Promise<void> {
    fixture = TestBed.createComponent(CashFlowsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    await flushAll(flows);
  }

  function type(selector: string, value: string): void {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  it('is a ledger of every deposit and withdrawal, newest first (F20)', async () => {
    await render();
    // The two returns live on Overview: no repeated figures or worked example here.
    expect(el.querySelector('.tiles')).toBeNull();
    expect(el.querySelector('#two-returns')).toBeNull();
    // BOOKS-X-1: the portfolio's PAPER or LIVE stamp sits next to the title.
    expect(el.querySelector('app-page-header .title-row app-book-stamp')).not.toBeNull();
    expect(el.querySelector('app-page-header')!.textContent).toContain('in net');
    const rows = [...el.querySelectorAll('tbody tr')].map((r) => r.textContent ?? '');
    expect(rows[0]).toContain('Withdrawal');
    expect(rows[0]).toContain('-$250.00');
    expect(rows[0]).toContain('Broker sync');
    expect(rows[1]).toContain('+$5,000.00');
    expect(rows[1]).toContain('Recorded here');
  });

  it('records a deposit after a ticket, then reloads', async () => {
    await render();
    type('#flow-amount', '1500');
    type('#flow-note', ' bonus ');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await tick();
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        confirmLabel: 'Record deposit',
        ticket: expect.objectContaining({ kind: 'Deposit', live: false }),
      }),
    );
    const req = await nextRequest(http, '/api/portfolios/pf_1/cash-flows', 'POST');
    expect(req.request.body).toEqual({
      kind: 'deposit',
      amount: 1500,
      flow_date: null,
      note: 'bonus',
    });
    req.flush({ ...FLOWS[0], id: 3, amount: 1500 });
    await flushAll();
    expect(el.querySelector<HTMLInputElement>('#flow-amount')!.value).toBe('');
  });

  it('records a withdrawal on a picked date', async () => {
    await render();
    const withdrawal = [...el.querySelectorAll<HTMLButtonElement>('[role=radio]')].find(
      (b) => b.textContent?.trim() === 'Withdrawal',
    )!;
    withdrawal.click();
    fixture.detectChanges();
    type('#flow-amount', '200');
    type('#flow-date', '2026-09-15');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await tick();
    const req = await nextRequest(http, '/api/portfolios/pf_1/cash-flows', 'POST');
    expect(req.request.body).toMatchObject({
      kind: 'withdrawal',
      amount: 200,
      flow_date: '2026-09-15',
    });
    req.flush({ ...FLOWS[1], id: 4 });
    await flushAll();
  });

  it('corrects a mistaken entry with a linked one, after a ticket (REQ-BOOKS-CF-7)', async () => {
    await render();
    const buttons = [...el.querySelectorAll<HTMLButtonElement>('app-data-table button')].filter(
      (b) => b.textContent?.trim() === 'Correct',
    );
    expect(buttons).toHaveLength(1); // never on the broker's entry
    buttons[0].click();
    await tick();
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ confirmLabel: 'Record the correction' }),
    );
    const req = await nextRequest(http, '/api/portfolios/pf_1/cash-flows/1/reverse', 'POST');
    expect(req.request.body).toEqual({ note: null });
    const entry: CashFlowView = { ...FLOWS[0], id: 2, kind: 'withdrawal', reverses_id: 1 };
    req.flush(entry);
    await flushAll([{ ...FLOWS[0], reversed_by: 2 }, entry]);
    const text = el.querySelector('app-data-table')!.textContent!;
    expect(text).toContain('Corrected');
    expect(text).toContain('Takes back the entry of');
  });

  function pay(currency: string): void {
    const select = el.querySelector<HTMLSelectElement>('#flow-currency')!;
    select.value = currency;
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
  }

  it('records money paid in another currency at the stored rate (REQ-BOOKS-CF-8)', async () => {
    await render();
    pay('EUR');
    expect(el.querySelector('label[for="flow-amount"]')!.textContent).toContain('EUR');
    expect(el.querySelector('#flow-currency-hint')!.textContent).toContain('Converted to USD');
    type('#flow-amount', '1000');
    type('#flow-date', '2026-09-15');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    const rate = await nextRequest(http, '/api/fx/rate');
    expect(rate.request.urlWithParams).toContain('base=EUR');
    rate.flush({ base_currency: 'EUR', quote_currency: 'USD', day: '2026-09-15', rate: 1.25 });
    await tick();
    const lines = confirm.mock.calls[0][0].ticket.lines as { label: string; value: string }[];
    expect(lines).toContainEqual({ label: 'Exchange rate', value: '1.25' });
    expect(lines).toContainEqual({ label: 'In USD', value: '$1,250.00' });
    const req = await nextRequest(http, '/api/portfolios/pf_1/cash-flows', 'POST');
    expect(req.request.body).toMatchObject({ amount: 1000, currency: 'EUR' });
    req.flush({ ...FLOWS[0], id: 5 });
    await flushAll();
  });

  it('says when no rate is stored, and records nothing', async () => {
    await render();
    pay('CHF');
    type('#flow-amount', '10');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    (await nextRequest(http, '/api/fx/rate')).flush({
      base_currency: 'CHF',
      quote_currency: 'USD',
      day: '2026-09-15',
      rate: null,
    });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('No exchange rate from CHF to USD is stored');
    expect(confirm).not.toHaveBeenCalled();
  });

  it('shows what was paid and the rate used', () => {
    expect(paidText({ original_amount: 1000, original_currency: 'EUR', fx_rate: 1.25 })).toBe(
      '€1,000.00 at 1.25',
    );
    expect(paidText({ original_amount: null, original_currency: null, fx_rate: null })).toBe('');
  });

  it('checks the amount before asking', async () => {
    await render();
    type('#flow-amount', '-5');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    expect(el.textContent).toContain('Enter an amount above 0.');
    expect(confirm).not.toHaveBeenCalled();
  });

  it('sends nothing when the ticket is cancelled', async () => {
    confirm.mockResolvedValue(false);
    await render();
    type('#flow-amount', '10');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await tick();
    http.expectNone({ method: 'POST' });
  });

  it('explains that a broker book gets its flows from the sync', async () => {
    current.set(book({ id: 'pf_1', name: 'Broker', kind: 'broker', trading: 'live' }));
    await render([]);
    expect(el.querySelector('#flow-amount')).toBeNull();
    expect(el.textContent).toContain('come in with each broker sync');
    expect(el.textContent).toContain('No deposits or withdrawals yet');
  });

  it('writes a withdrawal as money going out', () => {
    expect(signedAmount({ kind: 'withdrawal', amount: 5 })).toBe(-5);
    expect(signedAmount({ kind: 'deposit', amount: 5 })).toBe(5);
  });

  it('shows a viewer the ledger with no form and no Correct (REQ-BOOKS-ROLE-2)', async () => {
    allowed = false;
    await render();
    expect(el.querySelectorAll('tbody tr').length).toBeGreaterThan(0);
    expect(el.querySelector('form')).toBeNull();
    const buttons = [...el.querySelectorAll('button')].map((b) => b.textContent?.trim());
    expect(buttons).not.toContain('Correct');
  });

  it('keeps the typed amount and says why a deposit failed (REQ-BOOKS-ST-5)', async () => {
    await render();
    type('#flow-amount', '1500');
    type('#flow-note', 'bonus');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await tick();
    (await nextRequest(http, '/api/portfolios/pf_1/cash-flows', 'POST')).flush(
      { title: 'x', status: 409, detail: 'This portfolio is synced from a broker.' },
      { status: 409, statusText: 'Conflict' },
    );
    await flushAll();
    expect(el.querySelector('form app-write-error [role=alert]')?.textContent).toBe(
      'This portfolio is synced from a broker. Reload the page to see where it stands, then try again.',
    );
    expect(el.querySelector<HTMLInputElement>('#flow-amount')!.value).toBe('1500');
    expect(el.querySelector<HTMLInputElement>('#flow-note')!.value).toBe('bonus');
  });

  it('says the portfolios could not be read, with Try again, instead of loading for ever', async () => {
    state = 'failed';
    current.set(null as never);
    await render();
    const error = el.querySelector('app-error-state')!;
    expect(error.textContent).toContain('Could not load your portfolios');
    expect(error.querySelector('button')).not.toBeNull();
    expect(el.querySelector('app-loading-state')).toBeNull();
  });
});
