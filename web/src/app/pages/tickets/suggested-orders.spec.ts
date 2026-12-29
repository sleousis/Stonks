import type { Mock } from 'vitest';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, computed, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { OrderDraftView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { activeFormat, browserFormat } from '../../core/format/format';
import { StepUpService } from '../../core/auth/step-up.service';
import { type ConfirmOptions, ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { answerDialog, confirmButton, dialogForm } from '../../../testing/status-dialog';
import { provideFakeTax } from '../../../testing/fake-tax';
import { ApiError } from '../../core/http/api-error';
import {
  SuggestedOrders,
  assistantSourceLine,
  draftRefusalText,
  draftSource,
  draftSourceLine,
  draftStatus,
} from './suggested-orders';

function draft(over: Partial<OrderDraftView> = {}): OrderDraftView {
  return {
    mode: 'paper',
    live: false,
    id: 'od_1',
    portfolio_id: 'pf_1',
    ticker: 'AAA.US',
    currency: 'USD',
    side: 'buy',
    quantity: 5,
    order_type: 'market',
    limit_price: null,
    reference_price: 25,
    notional: 125,
    reason: 'momentum turned up',
    source: 'assistant',
    status: 'pending',
    client_id: null,
    conversation_id: 'conv_1',
    created_at: '2026-09-27T10:00:00Z',
    expires_at: '2026-09-28T10:00:00Z',
    decided_at: null,
    decided_by: null,
    decision_note: null,
    ...over,
  };
}

@Component({
  imports: [SuggestedOrders],
  template: `<app-suggested-orders [drafts]="drafts()" (changed)="changes = changes + 1" />`,
})
class Host {
  readonly drafts = signal<OrderDraftView[]>([]);
  changes = 0;
}

describe('SuggestedOrders', () => {
  let fixture: ComponentFixture<Host>;
  let http: HttpTestingController;
  let confirm: Mock<(o: ConfirmOptions) => Promise<boolean>>;
  let ensure: Mock<(reason?: string) => Promise<boolean>>;

  const checkStamps = vi.fn();

  function setup(trading: 'paper' | 'live' = 'paper') {
    checkStamps.mockClear();
    ensure = vi.fn(async () => true);
    const options = signal([book({ id: 'pf_1', name: 'Tess book', trading })]);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        provideFakeTax(),
        {
          provide: PortfolioContextService,
          useValue: { options: computed(() => options()), query: () => ({}), checkStamps },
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

  async function settle() {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  async function render(items: OrderDraftView[]) {
    fixture = TestBed.createComponent(Host);
    fixture.componentInstance.drafts.set(items);
    await settle();
    return fixture.nativeElement as HTMLElement;
  }

  const button = (el: HTMLElement, text: string) =>
    [...el.querySelectorAll<HTMLButtonElement>('article button')].find((b) =>
      b.textContent?.trim().startsWith(text),
    )!;

  it('shows each suggested order as a ticket with its source', async () => {
    setup();
    const el = await render([draft()]);
    const ticket = el.querySelector('article.ticket')!;
    expect(ticket.textContent).toContain('Buy');
    expect(ticket.textContent).toContain('AAA.US');
    expect(ticket.textContent).toContain('Tess book');
    expect(ticket.textContent).toContain('$125.00');
    expect(ticket.textContent).toContain('momentum turned up');
    expect(ticket.textContent).toContain('Suggested by the assistant');
    expect(ticket.textContent).toContain('PAPER');
    expect(ticket.classList).not.toContain('live');
  });

  it('checks PAPER or LIVE of each order against the portfolio list', async () => {
    setup();
    await render([draft({ live: true })]);
    expect(checkStamps).toHaveBeenCalledWith([expect.objectContaining({ live: true })]);
  });

  it('names an order you added yourself as yours, not as suggested (flow 2)', async () => {
    setup();
    const el = await render([draft({ source: 'console' })]);
    const source = el.querySelector('article.ticket .source')!;
    expect(source.textContent?.trim()).toBe('Added by you');
    expect(source.textContent).not.toContain('Suggested');
  });

  it('approves with a fresh code and the ticket, then asks for a new read', async () => {
    setup();
    const toast = vi.spyOn(TestBed.inject(ToastService), 'success');
    const el = await render([draft()]);
    button(el, 'Approve').click();
    const req = await nextRequest(http, '/api/orders/drafts/od_1/approve', 'POST');
    expect(ensure).toHaveBeenCalled();
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        confirmLabel: 'Approve and place',
        tone: 'default',
        typedConfirmation: undefined,
        ticket: expect.objectContaining({ side: 'buy', live: false }),
      }),
    );
    req.flush({
      draft: draft({ status: 'placed', client_id: 'manual:pf_1:x' }),
      order: {
        client_id: 'manual:pf_1:x',
        portfolio_id: 'pf_1',
        ticker: 'AAA.US',
        side: 'buy',
        quantity: 5,
        requested_quantity: 5,
        order_type: 'market',
        limit_price: null,
        reference_price: 25,
        status: 'filled',
        live: false,
      },
    });
    await settle();
    expect(toast).toHaveBeenCalledWith('Placed and filled: buy 5 AAA.US.');
    expect(fixture.componentInstance.changes).toBe(1);
  });

  it('types the ticker for a real-money book and shows a refusal on the card', async () => {
    // The list may be from before a stage change: the order itself says live.
    setup();
    const el = await render([draft({ live: true })]);
    expect(el.querySelector('article.ticket')?.classList).toContain('live');
    expect(el.querySelector('article.ticket')?.textContent).toContain('LIVE');
    button(el, 'Approve').click();
    const req = await nextRequest(http, '/api/orders/drafts/od_1/approve', 'POST');
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ tone: 'danger', typedConfirmation: 'AAA.US' }),
    );
    req.flush(
      {
        title: 'Conflict',
        status: 409,
        code: 'order_refused',
        detail: 'the risk rules refuse this order',
      },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    expect(el.querySelector('.failure')?.textContent).toContain('Not placed');
  });

  /** Approve a suggestion the server finds large. The confirm answers with `amountTyped`. */
  async function approveLarge(amountTyped: boolean) {
    setup();
    confirm.mockImplementation(async (o) =>
      o.confirmLabel === 'Place this large order' ? amountTyped : true,
    );
    const el = await render([draft()]);
    button(el, 'Approve').click();
    const first = await nextRequest(http, '/api/orders/drafts/od_1/approve', 'POST');
    expect(first.request.body?.confirm_amount).toBeUndefined();
    first.flush(
      {
        title: 'Conflict',
        status: 409,
        code: 'large_order_unconfirmed',
        detail: 'type the amount',
        large_order: {
          notional: 2500.4,
          quantity: 100,
          currency: 'USD',
          equity: 10000,
          median: null,
          reasons: ['it is 25% of the portfolio, above 10% of its value'],
        },
      },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    return el;
  }

  it('asks for the amount of a large suggestion and approves it with that (REQ-PORT-PRE-14)', async () => {
    const el = await approveLarge(true);
    expect(confirm.mock.lastCall![0]).toMatchObject({
      title: 'This order is for 100 shares, worth $2,500.40',
      typedConfirmation: '2500',
      tone: 'danger',
    });
    const again = await nextRequest(http, '/api/orders/drafts/od_1/approve', 'POST');
    expect(again.request.body).toEqual({ confirm_amount: 2500 });
    again.flush({
      draft: draft({ status: 'placed' }),
      order: { ticker: 'AAA.US', side: 'buy', quantity: 100, status: 'filled', live: false },
    });
    await settle();
    expect(el.querySelector('.failure')).toBeNull();
  });

  it('leaves a large suggestion waiting when the trader stops at the amount', async () => {
    const el = await approveLarge(false);
    http.expectNone('/api/orders/drafts/od_1/approve');
    expect(el.querySelector('.failure')).toBeNull();
    expect(button(el, 'Approve').disabled).toBe(false);
  });

  it('asks as for real money when the portfolio is not in the list', async () => {
    // The list failed to load, or the draft's portfolio is missing from it:
    // the order says itself that it is real money.
    setup();
    const el = await render([draft({ portfolio_id: 'pf_unknown', live: true })]);
    button(el, 'Approve').click();
    const req = await nextRequest(http, '/api/orders/drafts/od_1/approve', 'POST');
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        typedConfirmation: 'AAA.US',
        ticket: expect.objectContaining({ live: true }),
      }),
    );
    req.flush({}, { status: 409, statusText: 'Conflict' });
    await settle();
  });

  it('says not placed when the approved order comes back rejected', async () => {
    setup();
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    const el = await render([draft()]);
    button(el, 'Approve').click();
    (await nextRequest(http, '/api/orders/drafts/od_1/approve', 'POST')).flush({
      draft: draft({ status: 'placed' }),
      order: {
        client_id: 'manual:pf_1:x',
        portfolio_id: 'pf_1',
        ticker: 'AAA.US',
        side: 'buy',
        quantity: 5,
        requested_quantity: 5,
        order_type: 'market',
        limit_price: null,
        reference_price: 25,
        status: 'rejected',
        reason: 'not enough cash',
        live: false,
      },
    });
    await settle();
    expect(success).not.toHaveBeenCalled();
    expect(el.querySelector('.failure')?.textContent).toContain('not enough cash');
  });

  it('does nothing without the code', async () => {
    setup();
    const el = await render([draft()]);
    ensure.mockResolvedValueOnce(false);
    button(el, 'Approve').click();
    await tick(5);
    expect(confirm).not.toHaveBeenCalled();
    expect(http.match(() => true)).toHaveLength(0);
  });

  it('rejects with an optional note', async () => {
    setup();
    const el = await render([draft()]);
    button(el, 'Reject').click();
    await settle();
    // A paper order: no red button.
    const form = dialogForm(fixture.nativeElement as HTMLElement)!;
    expect(confirmButton(form).classList).not.toContain('btn-danger');
    answerDialog(fixture, { reason: 'not now' });
    const req = await nextRequest(http, '/api/orders/drafts/od_1/reject', 'POST');
    expect(req.request.body).toEqual({ note: 'not now' });
    req.flush(draft({ status: 'rejected' }));
    await settle();
    expect(fixture.componentInstance.changes).toBe(1);
  });

  it('holds an order while trading is stopped: no approve, and it says it comes back (REQ-UX-SAFE-4)', async () => {
    setup();
    const el = await render([draft({ held_by_halt: 7 })]);
    expect(el.textContent).toContain('It comes back when you resume.');
    expect(el.textContent).not.toContain('Expires');
    expect(button(el, 'Approve').disabled).toBe(true);
    expect(button(el, 'Reject').disabled).toBe(false);
  });

  it('shows no buttons on a decided order', async () => {
    setup();
    const el = await render([draft({ status: 'expired' })]);
    expect(el.textContent).toContain('Expired');
    expect(el.querySelectorAll('article button').length).toBe(0);
  });
});

describe('assistant suggestions in Approvals', () => {
  afterEach(() => activeFormat.set(browserFormat()));

  it('CHAT-GENUI-11: quotes the message and its time (C-ORD-18)', () => {
    const d = draft({
      ...({
        user_quote: 'Should I add to AAA?',
        user_message_at: '2026-09-27T09:58:00Z',
      } as object),
    });
    activeFormat.set({ locale: 'en-GB', timeZone: 'Europe/Berlin', dateStyle: 'iso' });
    expect(assistantSourceLine(d)).toBe(
      'Suggested by the assistant from your message at 11:58: "Should I add to AAA?"',
    );
    expect(assistantSourceLine(draft())).toBe('Suggested by the assistant');
  });

  it('CHAT-GENUI-11: links back to the chat message, or says Conversation deleted (C-ORD-19)', async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        provideFakeTax(),
        {
          provide: PortfolioContextService,
          useValue: {
            options: signal([book({ id: 'pf_1', name: 'Tess book' })]),
            query: () => ({}),
            checkStamps: vi.fn(),
          },
        },
        { provide: StepUpService, useValue: { ensure: vi.fn() } },
      ],
    });
    vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(true);
    vi.spyOn(TestBed.inject(SessionService), 'whyNot').mockReturnValue(null);
    const fx = TestBed.createComponent(Host);
    fx.componentInstance.drafts.set([
      draft({ ...({ message_id: 7 } as object) }),
      draft({ id: 'od_2', ...({ conversation_deleted: true } as object) }),
    ]);
    fx.detectChanges();
    await tick();
    fx.detectChanges();
    const el = fx.nativeElement as HTMLElement;
    const link = el.querySelector<HTMLAnchorElement>('a.chat-link')!;
    expect(link.getAttribute('href')).toBe('/assistant/conv_1?m=7');
    expect(el.querySelector('p.chat-link')?.textContent?.trim()).toBe('Conversation deleted');
    // Approve stays enabled on an assistant suggestion.
    const approve = [...el.querySelectorAll<HTMLButtonElement>('article button')].find((b) =>
      b.textContent?.trim().startsWith('Approve'),
    )!;
    expect(approve.disabled).toBe(false);
  });

  it('CHAT-MKT-2 and CHAT-MKT-4: price moved and voided refusals read C-ORD-13 and C-ORD-14', () => {
    const moved = new ApiError(409, 'Refused', 'moved', [], 'price_moved', null, {
      moved_pct: -3.24,
    });
    expect(draftRefusalText(moved)).toEqual({
      text: 'The price moved 3.2% since this was suggested.',
      recheck: true,
    });
    const voided = new ApiError(409, 'Refused', 'voided', [], 'draft_voided', null, {
      voided_reason: 'a split',
    });
    expect(draftRefusalText(voided)).toEqual({
      text: 'Voided: a split since this was suggested.',
      recheck: false,
    });
    expect(draftRefusalText(new Error('x'))).toBeNull();
  });

  it('CHAT-MKT-3, 4, 5, 9 and 10: the market refusals say what happened and what comes next', () => {
    const refused = (code: string, problem: Record<string, unknown> = {}) =>
      draftRefusalText(new ApiError(409, 'Refused', code, [], code, null, problem));
    expect(refused('session_closed')).toEqual({
      text: 'A market close passed since this was suggested. Check the price again.',
      recheck: true,
    });
    expect(refused('draft_voided', { voided_reason: 'ex_dividend' })).toEqual({
      text: 'Voided: an ex-dividend date since this was suggested.',
      recheck: false,
    });
    expect(refused('instrument_halted')?.text).toBe(
      'Trading in this instrument is halted. Approve it when trading resumes.',
    );
    expect(refused('tick_running')?.text).toBe(
      "Waiting for today's trading run to finish. Approve it when the run ends.",
    );
    const window = refused('window_closed', { opens_at: '2026-04-06T13:10:00+00:00' });
    expect(window?.recheck).toBe(false);
    expect(window?.text).toContain('The submit window opens');
  });
});

describe('suggested order words', () => {
  it('names statuses and sources', () => {
    expect(draftStatus('pending').label).toBe('Waiting for you');
    expect(draftSource('mcp')).toBe('an agent tool');
    expect(draftSourceLine('assistant')).toBe('Suggested by the assistant');
    expect(draftSourceLine('mcp')).toBe('Suggested by an agent tool');
    expect(draftSourceLine('console')).toBe('Added by you');
  });
});
