import type { Mock } from 'vitest';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type WritableSignal, computed, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { ManualOrderResult, HaltView } from '../../api/models';
import { CalendarsService } from '../../api/calendars.service';
import { provideApi } from '../../api/provide-api';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { type ConfirmOptions, ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { trigger } from '../../../testing/alert-trigger-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { latest, showLatestPrices } from '../../../testing/live-prices';
import { setTickers, tickerChips } from '../../../testing/ticker-field';
import { ETORO_STOP_NOTE, book } from '../../../testing/portfolio-fixtures';
import { ManualTicketPage, SLOW_CHECK_MS, orderLines } from './manual-ticket.page';
import { provideFakeCalendars } from '../../../testing/fake-calendars';
import { provideFakeTax } from '../../../testing/fake-tax';

function result(over: Partial<ManualOrderResult> = {}): ManualOrderResult {
  return {
    mode: 'paper',
    client_id: 'manual:pf_1:k1',
    portfolio_id: 'pf_1',
    ticker: 'AAA.US',
    side: 'buy',
    quantity: 10,
    requested_quantity: 10,
    order_type: 'market',
    limit_price: null,
    reference_price: 25,
    currency: 'USD',
    status: 'preview',
    live: false,
    adjustments: [],
    halt: null,
    ...over,
  };
}

describe('ManualTicketPage', () => {
  let fixture: ComponentFixture<ManualTicketPage>;
  let http: HttpTestingController;
  let confirm: Mock<(o: ConfirmOptions) => Promise<boolean>>;
  let ensure: Mock<(reason?: string) => Promise<boolean>>;
  const live = signal(false);
  const checkStamps = vi.fn();

  function setup(
    isLive = false,
    kind: 'simulated' | 'broker' = 'simulated',
    stop_note: string | null = null,
  ) {
    live.set(isLive);
    const trading = isLive ? 'live' : 'paper';
    const current = signal(book({ id: 'pf_1', name: 'Tess book', trading, kind, stop_note }));
    ensure = vi.fn(async () => true);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        provideFakeTax(),
        provideFakeCalendars(),
        {
          provide: PortfolioContextService,
          useValue: {
            current,
            options: computed(() => [current()]),
            live: computed(() => live()),
            selectedId: computed(() => 'pf_1'),
            state: () => 'ready',
            askedBefore: () => false,
            error: () => null,
            noBook: () => false,
            query: () => ({ portfolio_id: 'pf_1' }),
            checkStamps,
          },
        },
        { provide: StepUpService, useValue: { ensure } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
    confirm = vi.fn<(o: ConfirmOptions) => Promise<boolean>>(async () => true);
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockImplementation(confirm);
  }

  afterEach(() => http.verify());

  async function render(inputs: Record<string, string> = {}) {
    fixture = TestBed.createComponent(ManualTicketPage);
    for (const [k, v] of Object.entries(inputs)) fixture.componentRef.setInput(k, v);
    fixture.detectChanges();
    await settle();
    return fixture.nativeElement as HTMLElement;
  }

  async function settle() {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  function type(el: HTMLElement, selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement | HTMLTextAreaElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function pick(el: HTMLElement, group: string, label: string) {
    const radios = el.querySelectorAll<HTMLButtonElement>(
      `[role="radiogroup"][aria-label="${group}"] [role="radio"]`,
    );
    [...radios].find((r) => r.textContent?.trim() === label)!.click();
    fixture.detectChanges();
  }

  function fill(el: HTMLElement) {
    setTickers(fixture, 'mo-ticker', ['AAA.US']);
    type(el, '#mo-qty', '10');
    type(el, '#mo-reason', 'earnings dip');
  }

  const button = (el: HTMLElement, name: string) =>
    [...el.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent?.trim() === name,
    )!;

  it('shows the picked side clearly: a solid choice and a line in words (M13)', async () => {
    setup();
    const el = await render();
    const side = el.querySelector('[role="radiogroup"][aria-label="Side"]')!;
    expect(side.getAttribute('data-emphasis')).toBe('strong');
    expect(el.querySelector('.side-now')!.textContent).toContain('You are buying');
    pick(el, 'Side', 'Sell');
    expect(el.querySelector('.side-now')!.textContent).toContain('You are selling');
    expect(el.querySelector('.side-now app-side-tag')!.textContent).toContain('Sell');
  });

  /** The words a screen reader reads for an element named by `aria-labelledby` ids. */
  const nameOf = (el: HTMLElement, node: Element) =>
    (node.getAttribute('aria-labelledby') ?? '')
      .split(' ')
      .map((id) => el.querySelector(`#${id}`)?.textContent?.trim() ?? '')
      .join(' ');

  it('names the ticket with its mode and side in words, not colour alone (EXEC-MAN-18)', async () => {
    setup();
    const el = await render();
    const sheet = el.querySelector('.ticket-sheet')!;
    expect(nameOf(el, sheet)).toBe('PAPER, simulated money Order ticket');
    // The side is a word and a letter shape, never only green or red.
    const tag = el.querySelector('.side-now app-side-tag')!;
    expect(tag.querySelector('.visually-hidden')!.textContent).toBe('Buy');
    expect(el.querySelector('.side-now')!.getAttribute('aria-live')).toBe('polite');
    // The side picker is a radio group, so arrow keys move between Buy and Sell.
    const radios = el.querySelectorAll('[role="radiogroup"][aria-label="Side"] [role="radio"]');
    expect(radios.length).toBe(2);
  });

  it('names a real-money ticket LIVE, real money for screen readers (EXEC-MAN-18)', async () => {
    setup(true);
    const el = await render();
    const sheet = el.querySelector('.ticket-sheet')!;
    expect(nameOf(el, sheet)).toBe('LIVE, real money Order ticket');
  });

  it('shows the latest price beside the close a paper order fills at (REQ-LEAD-LIVE-5)', async () => {
    setup();
    showLatestPrices(latest({ ticker: 'AAA.US' }));
    const el = await render();
    expect(el.querySelector('app-live-price')).toBeNull();
    setTickers(fixture, 'mo-ticker', ['AAA.US']);
    fixture.detectChanges();
    const now = el.querySelector('.now')!.textContent;
    expect(now).toContain('$105.00');
    expect(now).toContain('+5.00%');
    expect(now).toContain('Real time, Cboe only, 3 s ago');
    expect(now).toContain('Last close $100.00');
  });

  it('asks for the latest price once a ticker is picked (REQ-LEAD-LIVE-5)', async () => {
    setup();
    const el = await render();
    setTickers(fixture, 'mo-ticker', ['AAA.US']);
    fixture.detectChanges();
    const req = await vi.waitFor(() =>
      http.expectOne((r) => r.urlWithParams === '/api/live-prices?tickers=AAA.US'),
    );
    const now = new Date().toISOString();
    req.flush({
      server_time: now,
      available: true,
      live_seconds: 60,
      prices: [
        {
          ticker: 'AAA.US',
          currency: 'USD',
          live: { ticker: 'AAA.US', price: 105, at: now, origin: 'stream', venue: 'Cboe' },
          close: 100,
          close_on: '2026-12-10',
          market_open: true,
        },
      ],
    });
    await settle();
    expect(el.querySelector('.now')?.textContent).toContain('$105.00');
  });

  it('says what is missing and sends nothing', async () => {
    setup();
    const el = await render();
    button(el, 'Review order').click();
    fixture.detectChanges();
    expect(el.querySelector('#mo-ticker-error')?.textContent).toContain('Enter a ticker');
    expect(el.querySelector('#mo-qty-error')?.textContent).toContain('above zero');
    expect(el.querySelector('#mo-reason-error')).not.toBeNull();
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
  });

  it('puts the cursor on the first field to fix when Review order is pressed too soon', async () => {
    setup();
    const el = await render();
    button(el, 'Review order').click();
    await settle();
    expect(document.activeElement?.id).toBe('mo-ticker-input');
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
  });

  it('works out a whole-share size from the risk and the stop', async () => {
    setup();
    const el = await render();
    fill(el);
    type(el, '#mo-stop', '24');
    type(el, '#mo-target', '28');
    type(el, '#mo-risk', '1');
    button(el, 'Work out size').click();
    const req = await nextRequest(http, '/api/orders/manual/plan', 'POST');
    expect(req.request.body).toMatchObject({
      portfolio_id: 'pf_1',
      ticker: 'AAA.US',
      side: 'buy',
      stop_price: 24,
      target_price: 28,
      risk_percent: 1,
      risk_amount: null,
    });
    req.flush({
      ticker: 'AAA.US',
      side: 'buy',
      entry_price: 25,
      entry_is_close: true,
      stop_price: 24,
      target_price: 28,
      equity: 10_000,
      cash: 10_000,
      risk_budget: 100,
      risk_per_share: 1,
      quantity: 100,
      risk_amount: 100,
      notional: 2_500,
      reward_risk: 3,
      capped_by: null,
      note: null,
    });
    await settle();
    expect(el.querySelector<HTMLInputElement>('#mo-qty')!.value).toBe('100');
    expect(el.querySelector('#mo-plan-result')?.textContent).toContain('3 to 1');
    button(el, 'Review order').click();
    const check = await nextRequest(http, '/api/orders/manual/preview', 'POST');
    expect(check.request.body).toMatchObject({ quantity: 100, stop_price: 24, target_price: 28 });
    confirm.mockResolvedValueOnce(false);
    check.flush(result({ quantity: 100, requested_quantity: 100, stop_price: 24, reward_risk: 3 }));
    await settle();
    const lines = confirm.mock.calls[0][0].ticket!.lines;
    expect(lines.map((l) => l.label)).toContain('Stop');
    expect(lines.find((l) => l.label === 'Reward to risk')?.value).toBe('3 to 1');
  });

  it('drops a size worked out for a stop that changed meanwhile', async () => {
    setup();
    const el = await render();
    fill(el);
    type(el, '#mo-stop', '24');
    type(el, '#mo-risk', '1');
    const qtyBefore = el.querySelector<HTMLInputElement>('#mo-qty')!.value;
    button(el, 'Work out size').click();
    const req = await nextRequest(http, '/api/orders/manual/plan', 'POST');
    // The trader moves the stop while the size is on its way.
    type(el, '#mo-stop', '20');
    req.flush({
      ticker: 'AAA.US',
      side: 'buy',
      entry_price: 25,
      entry_is_close: true,
      stop_price: 24,
      target_price: null,
      equity: 10_000,
      cash: 10_000,
      risk_budget: 100,
      risk_per_share: 1,
      quantity: 100,
      risk_amount: 100,
      notional: 2_500,
      reward_risk: null,
      capped_by: null,
      note: null,
    });
    await settle();
    expect(el.querySelector<HTMLInputElement>('#mo-qty')!.value).toBe(qtyBefore);
    expect(el.querySelector('#mo-plan-result')?.textContent).not.toContain('to 1');
    expect(el.querySelector('#mo-plan-result')?.textContent).toContain('whole shares');
  });

  it('drops a check made for another portfolio, and keeps what was typed (REQ-UX-SHELL-14)', async () => {
    setup();
    const el = await render();
    fill(el);
    const page = fixture.componentInstance as unknown as {
      plan: WritableSignal<unknown>;
      serverErrors: WritableSignal<unknown>;
    };
    page.plan.set({});
    const ctx = TestBed.inject(PortfolioContextService) as unknown as {
      current: WritableSignal<unknown>;
    };
    ctx.current.set(book({ id: 'pf_2', name: 'Other book' }));
    TestBed.tick();
    expect(page.plan()).toBeNull();
    expect(el.querySelector<HTMLInputElement>('#mo-qty')!.value).toBe('10');
  });

  it('asks for the stop and the risk before sizing', async () => {
    setup();
    const el = await render();
    setTickers(fixture, 'mo-ticker', ['AAA.US']);
    button(el, 'Work out size').click();
    fixture.detectChanges();
    expect(el.querySelector('#mo-stop-error')?.textContent).toContain('stop');
    expect(el.querySelector('#mo-risk-error')?.textContent).toContain('risk');
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
  });

  it('reviews the order in one step: one button, the ticket opens to place or cancel (PO-08)', async () => {
    setup();
    const el = await render();
    expect(button(el, 'Check order')).toBeUndefined();
    expect(button(el, 'Place order')).toBeUndefined();
    fill(el);
    pick(el, 'Order type', 'Limit');
    type(el, '#mo-limit', '24.5');
    button(el, 'Review order').click();
    const req = await nextRequest(http, '/api/orders/manual/preview', 'POST');
    expect(req.request.body).toMatchObject({
      portfolio_id: 'pf_1',
      ticker: 'AAA.US',
      side: 'buy',
      quantity: 10,
      order_type: 'limit',
      limit_price: 24.5,
      reason: 'earnings dip',
      allow_reduce: false,
    });
    expect(req.request.body.client_id).toMatch(/^console-/);
    confirm.mockResolvedValueOnce(false);
    req.flush(result({ order_type: 'limit', limit_price: 24.5 }));
    await settle();
    const options = confirm.mock.calls[0][0];
    expect(options.confirmLabel).toBe('Place order');
    expect(options.ticket?.live).toBe(false);
    const values = options.ticket!.lines.map((l) => l.value);
    expect(values).toContain('Tess book');
    expect(values).toContain('Limit at $24.50');
    expect(el.querySelector('[aria-label="Checked order"]')).toBeNull();
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
  });

  it('warns that a paper limit would not fill, and places nothing (REQ-EXEC-MAN-21)', async () => {
    setup();
    const el = await render();
    fill(el);
    pick(el, 'Order type', 'Limit');
    type(el, '#mo-limit', '24.5');
    button(el, 'Review order').click();
    const req = await nextRequest(http, '/api/orders/manual/preview', 'POST');
    req.flush(result({ order_type: 'limit', limit_price: 24.5, fills_now: false }));
    await settle();
    expect(confirm).not.toHaveBeenCalled();
    expect(el.querySelector('#mo-limit-error')?.textContent).toContain(
      'Your limit is below the last close, $25.00',
    );
    expect(el.textContent).toContain('Nothing was placed.');
    // Another price clears the warning.
    type(el, '#mo-limit', '25');
    fixture.detectChanges();
    expect(el.querySelector('#mo-limit-error')).toBeNull();
    expect(el.textContent).not.toContain('Nothing was placed.');
    expect(http.match((r) => r.url === '/api/orders/manual')).toHaveLength(0);
  });

  it('names a limit that really fills when the close has more decimals than the page shows', async () => {
    setup();
    const el = await render();
    fill(el);
    pick(el, 'Order type', 'Limit');
    type(el, '#mo-limit', '24.5');
    button(el, 'Review order').click();
    const req = await nextRequest(http, '/api/orders/manual/preview', 'POST');
    req.flush(
      result({ order_type: 'limit', limit_price: 24.5, fills_now: false, reference_price: 25.004 }),
    );
    await settle();
    expect(el.querySelector('#mo-limit-error')?.textContent).toContain(
      'Set it to $25.01 or higher',
    );
  });

  it('marks the reason as needed, with its rule, before anything is typed', async () => {
    setup();
    const el = await render();
    expect(el.querySelector('label[for="mo-reason"]')?.textContent).toContain('(needed)');
    expect(el.querySelector('#mo-reason')?.getAttribute('aria-required')).toBe('true');
    expect(el.querySelector('#mo-reason-hint')?.textContent).toContain('3 letters or more');
  });

  it('asks for a reason of 3 letters or more before anything is sent (PO-03)', async () => {
    setup();
    const el = await render();
    fill(el);
    type(el, '#mo-reason', 'ok');
    button(el, 'Review order').click();
    fixture.detectChanges();
    expect(el.querySelector('#mo-reason-error')?.textContent).toContain(
      'Say why in a few words (3 letters or more).',
    );
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
  });

  it('flags a stop on the wrong side of the price (PO-04)', async () => {
    setup();
    const el = await render();
    fill(el);
    pick(el, 'Order type', 'Limit');
    type(el, '#mo-limit', '187');
    type(el, '#mo-stop', '1000');
    button(el, 'Review order').click();
    fixture.detectChanges();
    expect(el.querySelector('#mo-stop-error')?.textContent).toContain(
      'For a buy, the stop goes below the price.',
    );
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
  });

  it('says a paper stop never sells and sizes from a percent of the portfolio (PO-04, PO-16)', async () => {
    setup();
    const el = await render();
    expect(el.querySelector('#mo-stop-hint')?.textContent).toContain(
      'Paper does not sell at your stop. It sets the size and goes in your journal.',
    );
    expect(el.textContent).toContain('Percent of portfolio');
    expect(el.textContent).not.toContain('Percent of book');
  });

  it('says a halt in words with a way to resume (PO-03)', async () => {
    setup();
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(
      {
        title: 'Conflict',
        status: 409,
        code: 'order_refused',
        detail:
          'trading is halted for this portfolio: kill (portfolio pf_c5e4a4fc1dd5): Stopped from the console.',
      },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    const alert = el.querySelector('app-order-refusal [role="alert"]')!;
    expect(alert.textContent).toContain(
      'Trading is stopped for Tess book. Resume it to place orders.',
    );
    expect(alert.textContent).not.toContain('pf_');
    expect(alert.querySelector('a')?.getAttribute('href')).toBe('/ops/halts');
  });

  it('places a paper order after the ticket and links to it under Orders', async () => {
    setup();
    const toast = vi.spyOn(TestBed.inject(ToastService), 'success');
    const el = await render();
    fill(el);
    pick(el, 'Side', 'Sell');
    button(el, 'Review order').click();
    const preview = await nextRequest(http, '/api/orders/manual/preview', 'POST');
    const key = preview.request.body.client_id;
    preview.flush(result({ side: 'sell' }));
    const placed = await nextRequest(http, '/api/orders/manual', 'POST');
    expect(ensure).not.toHaveBeenCalled();
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'Sell 10 AAA.US?',
        confirmLabel: 'Place order',
        typedConfirmation: undefined,
        ticket: expect.objectContaining({ side: 'sell', live: false }),
      }),
    );
    expect(placed.request.body).toMatchObject({ side: 'sell', client_id: key });
    placed.flush(result({ side: 'sell', status: 'filled', fill_price: 25 }));
    await settle();
    expect(toast).toHaveBeenCalledWith('Sold 10 AAA.US at $25.00.');
    expect(el.querySelector('.result')?.textContent).toContain('Filled at $25.00');
    // The order opens under Orders (F17), and the orders by hand are one link away (F16).
    expect(el.querySelector('.result a')?.getAttribute('href')).toMatch(/^\/orders\//);
    expect(el.querySelector('app-manual-orders-list')).toBeNull();
    expect(el.querySelector('.history a')?.getAttribute('href')).toBe('/orders?origin=manual');
    expect(el.querySelector<HTMLInputElement>('#mo-qty')!.value).toBe('');
  });

  it('asks before leaving with a typed order, and not once it is placed (REQ-UX-PAGE-12)', async () => {
    setup();
    const el = await render({ ticker: 'AAA.US', side: 'buy' });
    const page = fixture.componentInstance;
    // A prefilled ticker is not typed input.
    expect(page.hasUnsavedChanges()).toBe(false);
    type(el, '#mo-reason', 'earnings dip');
    expect(page.hasUnsavedChanges()).toBe(true);
    type(el, '#mo-qty', '10');
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(result());
    (await nextRequest(http, '/api/orders/manual', 'POST')).flush(
      result({ status: 'filled', fill_price: 25 }),
    );
    await settle();
    expect(page.hasUnsavedChanges()).toBe(false);
  });

  it('sends one order for a double tap, the button off until the answer (REQ-UX-MONEY-12)', async () => {
    setup();
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    button(el, 'Review order').click();
    fixture.detectChanges();
    expect(button(el, 'Review order').getAttribute('aria-disabled')).toBe('true');
    await tick();
    const previews = http.match((r) => r.url === '/api/orders/manual/preview');
    expect(previews.length).toBe(1);
    previews[0].flush(result({}));
    const placed = await nextRequest(http, '/api/orders/manual', 'POST');
    fixture.detectChanges();
    expect(button(el, 'Review order').getAttribute('aria-disabled')).toBe('true');
    placed.flush(result({ status: 'filled', fill_price: 25 }));
    await settle();
    http.expectNone('/api/orders/manual');
    expect(confirm).toHaveBeenCalledTimes(1);
  });

  it('asks for the amount typed back before a large order (REQ-PORT-PRE-14)', async () => {
    setup();
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    const large = {
      notional: 2500.4,
      currency: 'USD',
      equity: 10000,
      median: null,
      reasons: ['it is 25% of the portfolio, above 10% of its value'],
    };
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(
      result({ large_order: large }),
    );
    const placed = await nextRequest(http, '/api/orders/manual', 'POST');
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(confirm).toHaveBeenLastCalledWith(
      expect.objectContaining({
        title: 'This order is worth $2,500.40',
        typedConfirmation: '2500',
        tone: 'danger',
      }),
    );
    expect(confirm.mock.lastCall![0].message).toContain('It is 25% of the portfolio');
    expect(placed.request.body).toMatchObject({ confirm_amount: 2500 });
    placed.flush(result({ status: 'filled', fill_price: 25 }));
    await settle();
  });

  it('places nothing when the trader stops at the large-order check', async () => {
    setup();
    const el = await render();
    fill(el);
    confirm.mockImplementation(async (o) => o.typedConfirmation === undefined);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(
      result({
        large_order: { notional: 9000, currency: 'USD', equity: 10000, median: null, reasons: [] },
      }),
    );
    await settle();
    expect(confirm).toHaveBeenCalledTimes(2);
    http.expectNone('/api/orders/manual');
  });

  it('confirms as real money when the check says the book trades real money', async () => {
    // The picker thinks paper (the list failed, say); the server knows better.
    setup();
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(result({ live: true }));
    const placed = await nextRequest(http, '/api/orders/manual', 'POST');
    expect(ensure).toHaveBeenCalled();
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        tone: 'danger',
        typedConfirmation: 'AAA.US',
        ticket: expect.objectContaining({ live: true }),
      }),
    );
    placed.flush(result({ status: 'pending', live: true }));
    await settle();
  });

  it('keeps the form and warns when the order comes back rejected', async () => {
    setup();
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    const error = vi.spyOn(TestBed.inject(ToastService), 'error');
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(result());
    (await nextRequest(http, '/api/orders/manual', 'POST')).flush(
      result({ status: 'rejected', reason: 'not enough cash' }),
    );
    await settle();
    expect(success).not.toHaveBeenCalled();
    expect(error).toHaveBeenCalledWith(
      expect.stringContaining('not enough cash'),
      expect.anything(),
    );
    expect(el.querySelector<HTMLInputElement>('#mo-qty')!.value).toBe('10');
  });

  it('does not place when the ticket is cancelled', async () => {
    setup();
    const el = await render();
    fill(el);
    confirm.mockResolvedValueOnce(false);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(result());
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
  });

  it('shows a refusal with each rule and checks again with a smaller order', async () => {
    setup();
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(
      {
        title: 'Conflict',
        status: 409,
        code: 'order_refused',
        detail: 'the risk rules allow 4 of the 10 asked for',
        risk_adjustments: [
          {
            rule: 'max_position_weight',
            ticker: 'AAA.US',
            side: 'buy',
            original_quantity: 10,
            adjusted_quantity: 4,
            reason: 'caps the holding',
          },
        ],
      },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    const alert = el.querySelector('app-order-refusal [role="alert"]')!;
    expect(alert.textContent).toContain('allow 4 of the 10');
    expect(alert.textContent).toContain('Largest position');
    confirm.mockResolvedValueOnce(false);
    alert.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click();
    const again = await nextRequest(http, '/api/orders/manual/preview', 'POST');
    expect(again.request.body.allow_reduce).toBe(true);
    again.flush(result({ quantity: 4, requested_quantity: 10 }));
    await settle();
    const options = confirm.mock.calls[0][0];
    expect(options.message).toContain('The risk limits cut it to 4 of the 10 you asked for.');
    expect(options.ticket!.lines.map((l) => l.label)).toContain('Asked for');
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
  });

  it('asks for a fresh code and the typed ticker on a real-money book', async () => {
    setup(true);
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(result({ live: true }));
    const placed = await nextRequest(http, '/api/orders/manual', 'POST');
    expect(ensure).toHaveBeenCalledWith(expect.stringContaining('real-money'));
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        tone: 'danger',
        typedConfirmation: 'AAA.US',
        ticket: expect.objectContaining({ live: true }),
      }),
    );
    placed.flush(result({ live: true, status: 'pending' }));
    await settle();
    expect(el.querySelector('.stamp')?.textContent).toContain('LIVE');
  });

  it('stops when the code is not confirmed', async () => {
    setup(true);
    const el = await render();
    fill(el);
    ensure.mockResolvedValueOnce(false);
    button(el, 'Review order').click();
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
    expect(confirm).not.toHaveBeenCalled();
  });

  it('shows any other failure inline', async () => {
    setup();
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(
      { title: 'Not Found', status: 404, detail: 'no price for AAA.US' },
      { status: 404, statusText: 'Not Found' },
    );
    await settle();
    expect(el.querySelector('.failure')?.textContent).toContain(
      'No price for AAA.US. Reload the page to see what is there now.',
    );
  });

  it('says a slow check is still running and that nothing was placed (REQ-EXEC-MAN-19)', async () => {
    const paper = SLOW_CHECK_MS.paper;
    SLOW_CHECK_MS.paper = 1;
    try {
      setup();
      const el = await render();
      fill(el);
      button(el, 'Review order').click();
      const check = await nextRequest(http, '/api/orders/manual/preview', 'POST');
      await tick(10);
      fixture.detectChanges();
      expect(el.querySelector('.checking')?.textContent).toContain('Nothing has been placed.');
      confirm.mockResolvedValueOnce(false);
      check.flush(result());
      await settle();
      expect(el.querySelector('.checking')?.textContent?.trim()).toBe('');
    } finally {
      SLOW_CHECK_MS.paper = paper;
    }
  });

  it('says nothing was sent when the broker does not answer (REQ-EXEC-MAN-19)', async () => {
    setup(true, 'broker');
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(
      {
        type: 'about:blank',
        status: 503,
        code: 'upstream_unavailable',
        title: 'Service Unavailable',
        detail: 'The broker did not answer. Nothing was sent. Try again in a minute.',
      },
      { status: 503, statusText: 'Service Unavailable' },
    );
    await settle();
    expect(el.textContent).toContain('The broker did not answer. Nothing was sent.');
    expect(confirm).not.toHaveBeenCalled();
  });

  it('sends one order however often Review order is pressed (REQ-EXEC-MAN-15)', async () => {
    setup();
    const el = await render();
    fill(el);
    const review = button(el, 'Review order');
    review.click();
    review.click();
    review.click();
    const preview = await nextRequest(http, '/api/orders/manual/preview', 'POST');
    expect(http.match('/api/orders/manual/preview')).toHaveLength(0);
    preview.flush(result());
    const placed = await nextRequest(http, '/api/orders/manual', 'POST');
    review.click();
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
    expect(placed.request.body.client_id).toBe(preview.request.body.client_id);
    placed.flush(result({ status: 'filled', fill_price: 25 }));
    await settle();
    expect(confirm).toHaveBeenCalledTimes(1);
  });

  it('shows a stale price next to the ticker, with the date of the last close (REQ-EXEC-MAN-16)', async () => {
    setup();
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(
      {
        title: 'Conflict',
        status: 409,
        code: 'order_refused',
        field: 'ticker',
        detail:
          'no recent close for AAA.US in the lake: the last close is from 2026-04-01, older than 7 days',
      },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    const near = el.querySelector('#mo-ticker-error')?.textContent ?? '';
    expect(near).toContain('2026-04-01');
    expect(near).toMatch(/^\s*No recent close/);
    expect(el.querySelector('app-order-refusal')).toBeNull();
    // Typing again clears it.
    type(el, '#mo-qty', '5');
    expect(el.querySelector('#mo-ticker-error')).toBeNull();
  });

  it('puts a server check on a field next to that field', async () => {
    setup();
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(
      {
        title: 'Unprocessable',
        status: 422,
        detail: 'invalid',
        errors: [{ loc: ['body', 'quantity'], msg: 'Input should be less than or equal to 1e9' }],
      },
      { status: 422, statusText: 'Unprocessable Entity' },
    );
    await settle();
    expect(el.querySelector('#mo-qty-error')?.textContent).toContain('less than or equal');
  });

  it('asks for whole shares on a book at a broker (REQ-EXEC-MAN-15)', async () => {
    setup(false, 'broker');
    const el = await render();
    fill(el);
    type(el, '#mo-qty', '2.5');
    button(el, 'Review order').click();
    fixture.detectChanges();
    expect(el.querySelector('#mo-qty-error')?.textContent).toContain('whole number');
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
  });

  it('shows a partial fill: what filled, at what average, and what still works (REQ-EXEC-ORD-10)', async () => {
    setup();
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(result());
    (await nextRequest(http, '/api/orders/manual', 'POST')).flush(
      result({ status: 'partially_filled', fill_price: 25, filled_quantity: 4 }),
    );
    await settle();
    const text = el.querySelector('.result')?.textContent ?? '';
    expect(text).toContain('Filled 4 of 10 at $25.00 on average');
    expect(text).toContain('6 still working');
  });

  it('offers stop orders at a broker only, with a trigger and how long it works (REQ-EXEC-MAN-13)', async () => {
    setup(false, 'simulated');
    let el = await render();
    const labels = () =>
      [...el.querySelectorAll('[role="radiogroup"][aria-label="Order type"] [role="radio"]')].map(
        (r) => r.textContent?.trim(),
      );
    expect(labels()).toEqual(['Market', 'Limit']);
    fixture.destroy();
    TestBed.resetTestingModule();

    setup(false, 'broker');
    el = await render();
    expect(labels()).toEqual(['Market', 'Limit', 'Stop', 'Stop limit']);
    fill(el);
    pick(el, 'Order type', 'Stop limit');
    button(el, 'Review order').click();
    fixture.detectChanges();
    expect(el.querySelector('#mo-trigger-error')?.textContent).toContain('trigger price');
    expect(el.querySelector('#mo-limit-error')?.textContent).toContain('limit price');
    type(el, '#mo-trigger', '30');
    type(el, '#mo-limit', '30.5');
    pick(el, 'Works', 'Until cancelled');
    button(el, 'Review order').click();
    const checked = await nextRequest(http, '/api/orders/manual/preview', 'POST');
    expect(checked.request.body).toMatchObject({
      order_type: 'stop_limit',
      trigger_price: 30,
      limit_price: 30.5,
      time_in_force: 'gtc',
    });
    confirm.mockResolvedValueOnce(false);
    checked.flush(
      result({
        order_type: 'stop_limit',
        trigger_price: 30,
        limit_price: 30.5,
        time_in_force: 'gtc',
      }),
    );
    await settle();
    const lines = confirm.mock.calls[0][0].ticket!.lines;
    expect(lines.find((l) => l.label === 'Type')?.value).toBe('Stop at $30.00, limit $30.50');
    expect(lines.find((l) => l.label === 'Works')?.value).toBe('Until cancelled');
  });

  it('promises no stop where the broker cannot hold one (REQ-EXEC-DOWN-10)', async () => {
    setup(true, 'broker', ETORO_STOP_NOTE);
    const el = await render();
    const types = el.querySelectorAll(
      '[role="radiogroup"][aria-label="Order type"] [role="radio"]',
    );
    expect([...types].map((r) => r.textContent?.trim())).toEqual(['Market', 'Limit']);
    const hint = el.querySelector('#mo-stop-hint')?.textContent;
    expect(hint).toContain('Stonks cannot place a protective stop at eToro');
    expect(hint).toContain('Nothing sells at it.');
    expect(hint).not.toContain('Your broker gets a stop order');

    fill(el);
    type(el, '#mo-stop', '24');
    button(el, 'Review order').click();
    const answer = result({ live: true, stop_price: 24, stop_note: ETORO_STOP_NOTE });
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(answer);
    (await nextRequest(http, '/api/orders/manual', 'POST')).flush(answer);
    await settle();
    const lines = confirm.mock.calls[0][0].ticket!.lines;
    expect(lines.find((l) => l.label === 'Stop, plan only')?.value).toBe('$24.00');
    expect(lines.find((l) => l.label === 'Stop')).toBeUndefined();
    const said = el.querySelector('[data-testid="stop-not-held"]')?.textContent;
    expect(said).toContain('Nothing sells at your stop.');
    expect(el.textContent).not.toContain('The stop goes to your broker');
  });

  it('names the size in shares when a large order asks again (REQ-EXEC-MAN-14)', async () => {
    setup();
    const el = await render();
    fill(el);
    confirm.mockImplementation(async (o) => o.typedConfirmation === undefined);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(
      result({
        large_order: {
          notional: 250,
          quantity: 600,
          currency: 'USD',
          equity: 10000,
          median: null,
          reasons: ['it is 600 shares, above the 500 share confirmation level'],
        },
      }),
    );
    await settle();
    expect(confirm.mock.lastCall![0].title).toBe('This order is for 600 shares, worth $250.00');
    expect(confirm.mock.lastCall![0].message).toContain('600 shares');
    http.expectNone('/api/orders/manual');
  });

  it('lets an admin let a refused order through once, with a fresh code and a reason (REQ-PORT-PRE-11)', async () => {
    setup();
    const withReason = vi
      .spyOn(TestBed.inject(ConfirmService), 'confirmWithReason')
      .mockResolvedValue('known rebalance');
    const el = await render();
    fill(el);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(
      {
        title: 'Conflict',
        status: 409,
        code: 'order_refused',
        detail: 'the risk rules refuse this order',
        risk_adjustments: [
          {
            rule: 'max_weight_per_ticker',
            ticker: 'AAA.US',
            side: 'buy',
            original_quantity: 10,
            adjusted_quantity: 0,
            reason: 'caps the holding',
          },
        ],
      },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    button(el, 'Let it through once').click();
    const granted = await nextRequest(http, '/api/orders/manual/overrides', 'POST');
    expect(ensure).toHaveBeenCalledWith('Let one order through once.');
    expect(withReason.mock.calls[0][0].message).toContain('Max weight per ticker');
    expect(granted.request.body).toMatchObject({
      portfolio_id: 'pf_1',
      ticker: 'AAA.US',
      side: 'buy',
      max_quantity: 10,
      rule: 'max_weight_per_ticker',
      reason: 'known rebalance',
    });
    confirm.mockResolvedValueOnce(false);
    granted.flush({
      id: 'ovr_1',
      portfolio_id: 'pf_1',
      ticker: 'AAA.US',
      side: 'buy',
      max_quantity: 10,
      rule: 'max_weight_per_ticker',
      reason: 'known rebalance',
      granted_by: 'user:u1',
      granted_at: '2026-12-12T10:00:00Z',
      expires_at: '2026-12-12T11:00:00Z',
    });
    const again = await nextRequest(http, '/api/orders/manual/preview', 'POST');
    expect(again.request.body.override_id).toBe('ovr_1');
    again.flush(result());
    await settle();
  });

  describe('letting an order through once without a picked portfolio (REQ-PORT-PRE-11)', () => {
    const refuse = async (el: HTMLElement) => {
      fill(el);
      button(el, 'Review order').click();
      (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(
        {
          title: 'Conflict',
          status: 409,
          code: 'order_refused',
          detail: 'the risk rules refuse this order',
          risk_adjustments: [
            {
              rule: 'max_weight_per_ticker',
              ticker: 'AAA.US',
              side: 'buy',
              original_quantity: 10,
              adjusted_quantity: 0,
              reason: 'caps the holding',
            },
          ],
        },
        { status: 409, statusText: 'Conflict' },
      );
      await settle();
    };

    it('names the default portfolio, which no pick sends', async () => {
      setup();
      TestBed.inject(PortfolioContextService).query = () => ({});
      vi.spyOn(TestBed.inject(ConfirmService), 'confirmWithReason').mockResolvedValue('planned');
      await refuse(await render());
      button(fixture.nativeElement, 'Let it through once').click();
      const granted = await nextRequest(http, '/api/orders/manual/overrides', 'POST');
      expect(granted.request.body).toMatchObject({ portfolio_id: 'pf_1', reason: 'planned' });
      granted.flush({ title: 'x', status: 500, detail: 'x' }, { status: 500, statusText: 'x' });
      await settle();
    });

    it('says so before the code when it does not know the portfolio', async () => {
      setup();
      const load = vi.fn(async () => undefined);
      Object.assign(TestBed.inject(PortfolioContextService), {
        query: () => ({}),
        current: signal(null),
        load,
      });
      const el = await render();
      await refuse(el);
      button(el, 'Let it through once').click();
      await settle();
      // The list may only have failed to load: it is read again first.
      expect(load).toHaveBeenCalledWith(true);
      expect(el.querySelector('.failure')?.textContent).toContain('Pick a portfolio first.');
      expect(ensure).not.toHaveBeenCalled();
      http.expectNone('/api/orders/manual/overrides');
    });

    it('does not ask for a pick while the portfolios cannot be read', async () => {
      setup();
      Object.assign(TestBed.inject(PortfolioContextService), {
        query: () => ({}),
        current: signal(null),
        state: signal('failed'),
        load: vi.fn(async () => undefined),
      });
      const el = await render();
      await refuse(el);
      button(el, 'Let it through once').click();
      await settle();
      // There is no picker then, so the message says what is wrong instead.
      const said = el.querySelector('.failure')?.textContent;
      expect(said).toContain('Could not load your portfolios. Try again in a moment.');
      expect(said).not.toContain('Pick a portfolio');
    });
  });

  it('says why the portfolio is not known, reads the list again and keeps the order (WCAG 4.1.3)', async () => {
    setup();
    const load = vi.fn(async () => undefined);
    const state = signal('failed');
    Object.assign(TestBed.inject(PortfolioContextService), {
      query: () => ({}),
      current: signal(null),
      state,
      askedBefore: () => true,
      error: signal(new Error('down')),
      load,
    });
    const el = await render();
    fill(el);
    const failed = () => el.querySelector('app-no-book [role="alert"]');
    expect(failed()?.textContent).toContain('Could not load your portfolios');
    // Nobody knows yet whether this book is real money: never stamp it PAPER.
    const stamp = el.querySelector<HTMLElement>('#ticket-mode')!;
    const ticket = el.querySelector('.ticket-sheet')!;
    expect(stamp.style.visibility).toBe('hidden');
    expect(ticket.getAttribute('aria-labelledby')).toBe('ticket-form-title');
    button(el, 'Try again').click();
    expect(load).toHaveBeenCalledWith(true);
    state.set('ready');
    await settle();
    expect(failed()).toBeNull();
    expect(stamp.style.visibility).toBe('');
    expect(ticket.getAttribute('aria-labelledby')).toBe('ticket-mode ticket-form-title');
    expect(el.querySelector<HTMLInputElement>('#mo-qty')!.value).toBe('10');
  });

  it('keeps the focus on Review order while the check runs (WCAG 2.4.3)', async () => {
    setup();
    const el = await render();
    document.body.appendChild(fixture.nativeElement);
    fill(el);
    const review = button(el, 'Review order');
    review.focus();
    review.click();
    const check = await nextRequest(http, '/api/orders/manual/preview', 'POST');
    fixture.detectChanges();
    expect(review.getAttribute('aria-disabled')).toBe('true');
    expect(review.disabled).toBe(false);
    expect(document.activeElement).toBe(review);
    // A second press while it runs sends nothing.
    review.click();
    confirm.mockResolvedValueOnce(false);
    check.flush(result());
    await settle();
    expect(review.hasAttribute('aria-disabled')).toBe(false);
  });

  it('shows real money once the check says so, whatever the list said', async () => {
    setup(false, 'broker');
    const el = await render();
    fill(el);
    confirm.mockResolvedValueOnce(false);
    button(el, 'Review order').click();
    (await nextRequest(http, '/api/orders/manual/preview', 'POST')).flush(result({ live: true }));
    await settle();
    expect(confirm.mock.calls[0][0].ticket!.live).toBe(true);
    expect(el.querySelector('.ticket-sheet')?.classList).toContain('live');
    // The rail above says what the list says, so the list is checked too.
    expect(checkStamps).toHaveBeenCalledWith([expect.objectContaining({ live: true })]);
  });

  it('starts from the ticker and side in the address', async () => {
    setup();
    const el = await render({ ticker: 'bbb.us', side: 'sell' });
    expect(tickerChips(el, 'mo-ticker')).toEqual(['BBB.US']);
    const sell = el.querySelector('[aria-label="Side"] [aria-checked="true"]');
    expect(sell?.textContent?.trim()).toBe('Sell');
  });

  it('warns on the ticket when earnings fall before the next open', async () => {
    setup();
    const asked: string[][] = [];
    vi.spyOn(TestBed.inject(CalendarsService), 'earningsWarnings').mockImplementation(
      async (tickers: readonly string[]) => {
        asked.push([...tickers]);
        return {
          checked: [...tickers],
          warnings: [
            {
              ticker: 'AAA.US',
              report_date: '2026-10-29',
              before_after_market: 'before',
              next_open: '2026-10-29T13:30:00Z',
            },
          ],
        };
      },
    );
    const el = await render({ ticker: 'aaa.us' });
    await settle();
    expect(asked).toContainEqual(['AAA.US']);
    expect(el.querySelector('app-earnings-warning')?.textContent).toContain(
      'Earnings before the next open.',
    );
  });

  describe('while trading is stopped (REQ-UX-STATE-4)', () => {
    const halt = (stops: 'all' | 'buys') =>
      ({
        id: 1,
        kind: 'kill',
        scope: 'portfolio',
        portfolio_id: 'pf_1',
        user_id: null,
        halt: stops,
        active: true,
        reason: 'Odd fills.',
        tripped_by: 'system',
        tripped_at: '2026-12-11T15:39:00Z',
      }) as HaltView;
    const review = (el: HTMLElement) => el.querySelector<HTMLButtonElement>('button.confirm')!;
    const holds = async (quantity: number) => {
      (await nextRequest(http, '/api/portfolio')).flush({
        positions: [{ ticker: 'AAPL.US', quantity }],
      });
      await settle();
    };

    it('turns Review order off and says why', async () => {
      setup();
      TestBed.inject(HaltStateService).add(halt('all'));
      const el = await render({ ticker: 'AAPL.US', side: 'sell' });
      expect(review(el).disabled).toBe(true);
      expect(el.querySelector('#ticket-stopped')?.textContent).toBe(
        'Trading is stopped for Tess book.',
      );
      http.expectNone('/api/portfolio');
    });

    it('stops only buys when only buys are stopped', async () => {
      setup();
      TestBed.inject(HaltStateService).add(halt('buys'));
      const el = await render({ ticker: 'AAPL.US', side: 'buy' });
      await holds(5);
      expect(review(el).disabled).toBe(true);
      expect(el.querySelector('#ticket-stopped')?.textContent).toContain('New buys are stopped');
    });

    it('lets a buy close a short, which the halt never holds', async () => {
      setup();
      TestBed.inject(HaltStateService).add(halt('buys'));
      const el = await render({ ticker: 'AAPL', side: 'buy' });
      await holds(-5);
      expect(review(el).disabled).toBe(false);
    });

    it('holds a ticket from an alert only when all orders are stopped', async () => {
      setup();
      TestBed.inject(HaltStateService).add(halt('buys'));
      const el = await render({ ticker: 'UP.US', alert: 'price.12' });
      (await nextRequest(http, '/api/alert-triggers/price.12')).flush(trigger());
      await settle();
      expect(review(el).disabled).toBe(false);
      TestBed.inject(HaltStateService).add({ ...halt('all'), id: 2 });
      await settle();
      expect(review(el).disabled).toBe(true);
    });

    it('never holds a sell when only buys are stopped', async () => {
      setup();
      TestBed.inject(HaltStateService).add(halt('buys'));
      const el = await render({ ticker: 'AAPL.US', side: 'sell' });
      expect(review(el).disabled).toBe(false);
    });
  });

  it('opens empty from an alert, with its price next to the last close (REQ-UX-XAREA-5)', async () => {
    setup();
    const el = await render({ ticker: 'up.us', alert: 'price.12' });
    (await nextRequest(http, '/api/alert-triggers/price.12')).flush(trigger());
    await settle();
    expect(tickerChips(el, 'mo-ticker')).toEqual(['UP.US']);
    expect(el.querySelector('.book')?.textContent).toContain('Tess book');
    expect(el.querySelector('app-mode-stamp')).not.toBeNull();
    // Side and quantity are the trader's to pick.
    const sides = el.querySelectorAll('[role="radiogroup"][aria-label="Side"] [role="radio"]');
    expect([...sides].map((s) => s.getAttribute('aria-checked'))).toEqual(['false', 'false']);
    expect(el.querySelector<HTMLInputElement>('#mo-qty')!.value).toBe('');
    const note = el.querySelector('.from-alert')!.textContent!;
    expect(note).toContain('251.5');
    expect(note).toContain('260.25');

    // Without a side nothing is checked or placed.
    type(el, '#mo-qty', '10');
    type(el, '#mo-reason', 'breakout held');
    await fixture.componentInstance.place();
    await settle();
    expect(el.querySelector('[data-error="side"]')?.textContent).toContain('Pick buy or sell.');
    http.expectNone('/api/orders/manual/preview');
    pick(el, 'Side', 'Sell');
    await settle();
    expect(el.querySelector('[data-error="side"]')).toBeNull();
    expect(el.textContent).toContain('You are selling');
  });
});

describe('orderLines', () => {
  it('shows the smaller quantity next to the ask', () => {
    const lines = orderLines(result({ quantity: 4, requested_quantity: 10 }), 'Book');
    expect(lines.map((l) => l.label)).toEqual([
      'Portfolio',
      'Ticker',
      'Quantity',
      'Asked for',
      'Type',
      'Last close',
      'About',
      'Costs and fees',
    ]);
    expect(lines.find((l) => l.label === 'About')?.value).toBe('$100.00');
  });

  it("shows the cost model's estimate on a paper ticket too (REQ-UX-MONEY-8)", () => {
    const costs = { spread_and_impact: 0.2, fees: 1, total: 1.2, model: 'cost_model' as const };
    const lines = orderLines(result({ estimated_costs: costs }), 'Book');
    expect(lines.find((l) => l.label === 'Costs and fees')?.value).toBe('about $1.20');
  });

  it('says a paper market order fills at the last close (PO-16)', () => {
    const paper = orderLines(result(), 'Book');
    expect(paper.find((l) => l.label === 'Type')?.value).toBe('Market, fills at the last close');
    const live = orderLines(result({ live: true }), 'Book');
    expect(live.find((l) => l.label === 'Type')?.value).toBe('Market, at the next price');
  });

  it("names the instrument's currency on every price, not the portfolio's (REQ-UX-MONEY-10)", () => {
    const lines = orderLines(
      result({ currency: 'EUR', order_type: 'limit', limit_price: 9 }),
      'Book',
    );
    const value = (label: string) => lines.find((l) => l.label === label)?.value;
    expect(value('Type')).toBe('Limit at €9.00');
    expect(value('Last close')).toContain('€');
    expect(value('About')).toContain('€');
    expect(lines.map((l) => l.value).join(' ')).not.toContain('$');
  });
});
