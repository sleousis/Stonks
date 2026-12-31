import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { ActivatedRoute, convertToParamMap, provideRouter } from '@angular/router';
import { BehaviorSubject } from 'rxjs';

import type { OrderDraftView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import type { TicketView } from '../../api/tickets.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import type { HaltView } from '../../api/models';
import { ToastService } from '../../core/notify/toast.service';
import { TicketCountService } from '../../core/tickets/ticket-count.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { provideFakeTax } from '../../../testing/fake-tax';
import { book } from '../../../testing/portfolio-fixtures';
import { serverSaysMoved } from '../../../testing/console-events';
import { nextRequest, page, tick } from '../../../testing/http';
import { APPROVED_AS_SUGGESTED } from './ticket-actions';
import { SuggestedOrders } from './suggested-orders';
import { TicketsPage } from './tickets.page';

function ticket(over: Partial<TicketView> = {}): TicketView {
  return {
    mode: 'approve',
    live: true,
    id: 'tkt_0000000000000001',
    portfolio_id: 'pf_live',
    portfolio_name: 'Growth',
    tick_id: 'tick_1',
    as_of: '2026-03-17',
    client_id: '2026-03-17:pf_live:momentum_1a2b3c4d:AAPL.US:buy',
    strategy_id: 'momentum_1a2b3c4d',
    strategy_name: null,
    ticker: 'AAPL.US',
    side: 'buy',
    quantity: 5,
    order_type: 'market',
    limit_price: null,
    position_effect: 'open',
    reference_price: 200,
    notional: 1000,
    what_if: null,
    reason: { score: 0.42, strategy_id: 'momentum_1a2b3c4d' },
    rules: [{ rule: 'max_weight_per_ticker', reason: 'cut to 10% of the book' }],
    hold: 'approve_mode',
    status: 'awaiting_approval',
    sends_to: 'broker',
    submit_after: '2026-03-18T13:10:00Z',
    expires_at: '2026-03-18T13:28:00Z',
    decided_by: null,
    decided_at: null,
    decision_reason: null,
    submitted_at: null,
    status_reason: null,
    created_at: '2026-03-17T20:45:00Z',
    ...over,
  };
}

function draft(over: Partial<OrderDraftView> = {}): OrderDraftView {
  return {
    mode: 'paper',
    live: false,
    id: 'od_1',
    portfolio_id: 'pf_1',
    ticker: 'AAA.US',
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

const MSFT = ticket({
  id: 'tkt_0000000000000002',
  ticker: 'MSFT.US',
  client_id: '2026-03-17:pf_live:momentum_1a2b3c4d:MSFT.US:buy',
  notional: 500,
});

describe('TicketsPage', () => {
  let fixture: ComponentFixture<TicketsPage>;
  let controller: HttpTestingController;
  const params = new BehaviorSubject(convertToParamMap({}));

  beforeEach(async () => {
    params.next(convertToParamMap({}));
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        provideFakeTax(),
        { provide: ActivatedRoute, useValue: { queryParamMap: params } },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(controller, '/api/auth/me')).flush({ ...TRADER, via: 'session' });
    await loading;
  });

  afterEach(() => controller.verify());

  async function render(items: TicketView[], drafts: OrderDraftView[] = []) {
    fixture = TestBed.createComponent(TicketsPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/tickets')).flush(page(items));
    (await nextRequest(controller, '/api/orders/drafts')).flush(page(drafts));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function button(el: HTMLElement, text: string, index = 0) {
    return [...el.querySelectorAll<HTMLButtonElement>('button')].filter((b) =>
      b.textContent!.trim().startsWith(text),
    )[index];
  }

  it('shows each waiting order as a live ticket, grouped by run', async () => {
    const el = await render([ticket(), MSFT]);
    expect(el.querySelector('.run h3')!.textContent).toContain('Growth');
    expect(el.querySelector('h2')!.textContent).toContain('From strategies you follow');
    expect(el.textContent).toContain('2 orders wait for you');
    const cards = el.querySelectorAll('article.ticket');
    expect(cards.length).toBe(2);
    expect(cards[0].classList.contains('live')).toBe(true);
    expect(cards[0].textContent).toContain('AAPL.US');
    expect(cards[0].textContent).toContain('At the open');
    expect(cards[0].textContent).toContain('You approve each trade of this strategy.');
    expect(cards[0].textContent).toContain('Checked by 1 rule');
    expect(cards[0].querySelector('app-mode-stamp')!.textContent).toContain('LIVE');
    expect(button(el, 'Approve all 2')).toBeTruthy();
    expect(el.querySelector('.head-note')!.textContent).toContain(
      'What you approve is sent shortly before the next open.',
    );
  });

  function linkTo(id: string): void {
    params.next(convertToParamMap({ ticket: id }));
  }

  it('marks the waiting ticket a notification links to (REQ-ADV-OPTLIVE-18)', async () => {
    linkTo(MSFT.id);
    const el = await render([ticket(), MSFT]);
    const linked = el.querySelectorAll('article.ticket.linked');
    expect(linked.length).toBe(1);
    expect(linked[0].textContent).toContain('MSFT.US');
    expect(linked[0].getAttribute('aria-current')).toBe('true');
  });

  it('opens a decided ticket on its own in History, then shows all', async () => {
    const done = { ...MSFT, status: 'expired' as const };
    linkTo(done.id);
    const el = await render([ticket({ status: 'filled' }), done]);
    expect(el.textContent).toContain('This is the order from your notification.');
    expect(el.querySelector('app-data-table')!.textContent).toContain('MSFT.US');
    expect(el.querySelector('app-data-table')!.textContent).not.toContain('AAPL.US');
    button(el, 'Show all tickets').click();
    fixture.detectChanges();
    expect(el.querySelector('app-data-table')!.textContent).toContain('AAPL.US');
    expect(el.textContent).not.toContain('This is the order from your notification.');
  });

  it('keeps the nav badge in step with what waits (22.10)', async () => {
    vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
    const count = TestBed.inject(TicketCountService);
    const el = await render([ticket(), MSFT]);
    expect(count.waiting()).toBe(2);
    button(el, 'Approve', 1).click();
    (await nextRequest(controller, '/api/tickets/approve', 'POST')).flush({
      items: [ticket({ status: 'approved' })],
    });
    await tick();
    fixture.detectChanges();
    expect(count.waiting()).toBe(1);
  });

  it("shows a ticket's money in its instrument's currency (REQ-UX-MONEY-10)", async () => {
    const ctx = TestBed.inject(PortfolioContextService);
    const loading = ctx.load();
    (await nextRequest(controller, '/api/portfolios')).flush(
      page([book({ id: 'pf_live', name: 'Growth', trading: 'live', base_currency: 'USD' })]),
    );
    await loading;
    const el = await render([ticket({ currency: 'EUR' })]);
    const card = el.querySelector('article.ticket')!;
    expect(card.textContent).toContain('€');
    expect(card.textContent).not.toContain('$');
  });

  it('reads the portfolios again when a ticket says real money and the list says paper', async () => {
    const ctx = TestBed.inject(PortfolioContextService);
    const paper = { id: 'pf_live', name: 'Growth', live_stage: 'broker_paper' as const };
    const loading = ctx.load();
    (await nextRequest(controller, '/api/portfolios')).flush(
      page([book({ ...paper, trading: 'paper' })]),
    );
    await loading;
    const el = await render([ticket({ live: true })]);
    expect(el.querySelector('.run-head app-mode-stamp')?.textContent).toContain('LIVE');
    (await nextRequest(controller, '/api/portfolios')).flush(
      page([book({ ...paper, trading: 'live', live_stage: 'live_small' })]),
    );
    await tick();
    // The rail above the tickets says the same.
    expect(ctx.live()).toBe(true);
  });

  it('states the code step only when approving will ask for one (flow 2)', async () => {
    let el = await render([ticket()]);
    expect(el.querySelector('.lead')!.textContent).toContain(
      'Approving asks for a code from your authenticator app.',
    );
    fixture.destroy();
    TestBed.inject(SessionService)['meSignal'].update((me) =>
      me ? { ...me, mfa_fresh: true } : me,
    );
    el = await render([ticket()]);
    expect(el.querySelector('.lead')!.textContent).not.toContain('authenticator');
  });

  it('names the strategy that suggested each ticket (flow 2)', async () => {
    const el = await render([ticket({ strategy_name: 'Momentum' })]);
    expect(el.querySelector('article.ticket .meta')!.textContent).toContain(
      'Suggested by Momentum',
    );
  });

  it('shows a viewer the tickets with no approve or reject control (REQ-EXEC-TKT-18)', async () => {
    vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(false);
    const el = await render([ticket(), MSFT]);
    expect(el.textContent).toContain('MSFT.US');
    expect(button(el, 'Approve')).toBeUndefined();
    expect(button(el, 'Reject')).toBeUndefined();
    expect(el.querySelector('app-permission-note')).not.toBeNull();
  });

  it('lists tickets shared with you read only, and counts none as waiting (REQ-EXEC-TKT-18)', async () => {
    const theirs = { shared_by: 'Alex', shared_currency: 'EUR', portfolio_name: 'Their book' };
    const el = await render([
      ticket({ ...theirs, id: 'tkt_s1' }),
      ticket({ ...theirs, id: 'tkt_s2', ticker: 'OLD.US', status: 'rejected', hold: null }),
    ]);
    expect(el.textContent).toContain('Nothing waits for you');
    const shared = el.querySelector('app-shared-tickets')!;
    expect(shared.textContent).toContain('Shared with you');
    expect(shared.textContent).toContain('AAPL.US');
    expect(shared.textContent).toContain('€1,000');
    expect(shared.textContent).toContain('Waiting for its owner');
    expect(shared.textContent).not.toContain('OLD.US');
    expect(button(el, 'Approve')).toBeUndefined();
    expect(button(el, 'Reject')).toBeUndefined();
    expect(TestBed.inject(TicketCountService).waiting()).toBe(0);

    [...el.querySelectorAll<HTMLElement>('[role=tab]')]
      .find((b) => b.textContent?.includes('History'))!
      .click();
    fixture.detectChanges();
    const past = el.querySelector('app-shared-tickets')!;
    expect(past.textContent).toContain('OLD.US');
    expect(past.textContent).toContain('Rejected. Nothing was sent.');
    expect(past.textContent).not.toContain('by you');
    expect(el.textContent).toContain('No tickets yet');
  });

  it('says so when nothing waits', async () => {
    const el = await render([ticket({ status: 'filled', hold: null })]);
    expect(el.textContent).toContain('Nothing waits for you');
  });

  it('approves one ticket after a fresh code', async () => {
    const stepUp = vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    const el = await render([ticket(), MSFT]);
    button(el, 'Approve', 1).click();
    const req = await nextRequest(controller, '/api/tickets/approve', 'POST');
    expect(stepUp).toHaveBeenCalledWith('Approve Buy AAPL.US.');
    expect(req.request.body).toEqual({
      ticket_ids: ['tkt_0000000000000001'],
      reason: APPROVED_AS_SUGGESTED,
    });
    req.flush({ items: [ticket({ status: 'approved', decided_by: 'user:usr_t' })] });
    await tick();
    fixture.detectChanges();
    expect(el.querySelectorAll('article.ticket').length).toBe(1);
    expect(success).toHaveBeenCalledWith(expect.stringContaining('It goes to your broker'));
  });

  it('keeps the focus while it approves, then goes to the list title (WCAG 2.4.3)', async () => {
    vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
    const el = await render([ticket(), MSFT]);
    document.body.append(el);
    const approve = button(el, 'Approve', 1);
    approve.focus();
    approve.click();
    const sent = await nextRequest(controller, '/api/tickets/approve', 'POST');
    fixture.detectChanges();
    expect(approve.getAttribute('aria-disabled')).toBe('true');
    expect(document.activeElement).toBe(approve);
    sent.flush({ items: [ticket({ status: 'approved' })] });
    await tick();
    fixture.detectChanges();
    await fixture.whenStable();
    // Never on the next order's buttons: a second Enter must not decide it.
    expect(document.activeElement).toBe(el.querySelector('.view h2'));
    el.remove();
  });

  it('goes to the list title once a decided suggested order has left (WCAG 2.4.3)', async () => {
    const el = await render([ticket()], [draft(), draft({ id: 'od_2' })]);
    document.body.append(el);
    const reload = async (drafts: OrderDraftView[]) => {
      const orders = fixture.debugElement.query(By.directive(SuggestedOrders));
      orders.triggerEventHandler('changed');
      // The pressed button is off or gone while the list is read again.
      (document.activeElement as HTMLElement | null)?.blur();
      const read = await nextRequest(controller, '/api/orders/drafts');
      fixture.detectChanges();
      expect(document.activeElement).toBe(document.body);
      read.flush(page(drafts));
      await tick();
      fixture.detectChanges();
      await fixture.whenStable();
    };
    await reload([draft()]);
    expect(document.activeElement?.id).toBe('suggested');
    // The last one leaves its section too.
    await reload([]);
    expect(document.activeElement?.id).toBe('from-strategies');
    el.remove();
  });

  it('shows the most an options strategy can lose, and which strategy asked', async () => {
    const el = await render([
      ticket({
        strategy_id: null,
        option_strategy: 'cash_secured_put',
        worst_loss: { amount: 180, currency: 'USD', eur: 163.64, covered_by: 'cash' },
      }),
      MSFT,
    ]);
    const [option, stock] = [...el.querySelectorAll('article.ticket')];
    expect(option.querySelector('[data-testid="worst-loss"]')!.textContent).toContain(
      '€163.64, covered by cash',
    );
    expect(option.textContent).toContain('Suggested by Cash secured put');
    expect(stock.querySelector('[data-testid="worst-loss"]')).toBeNull();
  });

  it('sends one approval for a double click while the code check runs', async () => {
    let pass!: (ok: boolean) => void;
    vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockReturnValue(
      new Promise<boolean>((resolve) => (pass = resolve)),
    );
    const el = await render([ticket(), MSFT]);
    button(el, 'Approve', 1).click();
    button(el, 'Approve', 1).click();
    pass(true);
    await tick();
    const reqs = controller.match('/api/tickets/approve');
    expect(reqs.length).toBe(1);
    reqs[0].flush({ items: [ticket({ status: 'approved' })] });
    await tick();
  });

  it('sends nothing when the code is cancelled', async () => {
    vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(false);
    const el = await render([ticket()]);
    button(el, 'Approve').click();
    await tick();
    controller.expectNone('/api/tickets/approve');
  });

  it('approves a whole run with one ticket and one code', async () => {
    vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    const el = await render([ticket(), MSFT]);
    button(el, 'Approve all 2').click();
    const req = await nextRequest(controller, '/api/tickets/approve', 'POST');
    const options = confirm.mock.calls[0][0];
    expect(options.ticket?.live).toBe(true);
    expect(options.ticket?.lines.find((l) => l.label === 'Orders')?.value).toBe('2');
    expect(req.request.body).toEqual({
      ticket_ids: ['tkt_0000000000000001', 'tkt_0000000000000002'],
      reason: APPROVED_AS_SUGGESTED,
    });
    req.flush({
      items: [ticket({ status: 'approved' }), { ...MSFT, status: 'approved' }],
    });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Nothing waits for you');
  });

  it('rejects with a reason', async () => {
    const el = await render([ticket()]);
    button(el, 'Reject').click();
    await tick();
    fixture.detectChanges();
    const dialog = el.querySelector('dialog')!;
    const submit = [...dialog.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent!.trim() === 'Reject',
    )!;
    submit.click();
    fixture.detectChanges();
    expect(dialog.textContent).toContain('Say why');
    controller.expectNone('/api/tickets/tkt_0000000000000001/reject');

    const area = dialog.querySelector<HTMLTextAreaElement>('textarea')!;
    area.value = 'too big today';
    area.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    submit.click();
    const req = await nextRequest(controller, '/api/tickets/tkt_0000000000000001/reject', 'POST');
    expect(req.request.body).toEqual({ reason: 'too big today' });
    req.flush(ticket({ status: 'rejected', decision_reason: 'too big today' }));
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Nothing waits for you');
  });

  it('lists what became of every ticket in History', async () => {
    const el = await render([
      ticket({ status: 'filled', hold: null, decided_by: 'service:system' }),
      { ...MSFT, status: 'expired' },
    ]);
    el.querySelector<HTMLButtonElement>('#approvals-tab-history')!.click();
    fixture.detectChanges();
    expect(el.querySelector('#approvals-tab-history')!.getAttribute('aria-selected')).toBe('true');
    expect(el.textContent).toContain('Filled');
    expect(el.textContent).toContain('Expired');
    expect(el.textContent).toContain('Auto');
  });

  it('opens History and its range from the address, so Back and a shared link return there (REQ-UX-NAV-12)', async () => {
    params.next(convertToParamMap({ view: 'history', range: '30' }));
    const el = await render([
      ticket({ status: 'filled', hold: null, decided_by: 'service:system' }),
    ]);
    expect(el.querySelector('#approvals-tab-history')!.getAttribute('aria-selected')).toBe('true');
    const picked = el.querySelector('.history-range [aria-checked="true"]');
    expect(picked?.textContent).toContain('30 days');
  });

  it('says what became of each ticket in words (REQ-EXEC-TKT-15)', async () => {
    const el = await render([
      ticket({ status: 'expired', hold: null }),
      {
        ...MSFT,
        status: 'rejected',
        decided_by: 'user:usr_t',
        decision_reason: 'too big today',
      },
    ]);
    el.querySelector<HTMLButtonElement>('#approvals-tab-history')!.click();
    fixture.detectChanges();
    expect(el.textContent).toContain('without approval. Nothing was sent.');
    expect(el.textContent).toContain('Rejected by you: too big today. Nothing was sent.');
  });

  it('shows an approved ticket a halt holds as Held, naming the halt (REQ-EXEC-TKT-15)', async () => {
    TestBed.inject(HaltStateService).add({
      id: 4,
      kind: 'kill',
      scope: 'portfolio',
      portfolio_id: 'pf_live',
      user_id: null,
      halt: 'all',
      active: true,
    } as HaltView);
    const el = await render([ticket({ status: 'approved', decided_by: 'user:usr_t' })]);
    el.querySelector<HTMLButtonElement>('#approvals-tab-history')!.click();
    fixture.detectChanges();
    expect(el.querySelector('app-status-pill')!.textContent).toContain('Held');
    expect(el.textContent).toContain('Held by Stop trading. Nothing is sent until it ends.');
  });

  it('answers a stale approve with "This was not done" and reads the list again (REQ-UX-MONEY-11)', async () => {
    vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
    const error = vi.spyOn(TestBed.inject(ToastService), 'error');
    const el = await render([ticket()]);
    button(el, 'Approve').click();
    (await nextRequest(controller, '/api/tickets/approve', 'POST')).flush(
      {
        title: 'Conflict',
        status: 409,
        detail: 'ticket tkt_0000000000000001 is rejected, not awaiting approval',
      },
      { status: 409, statusText: 'Conflict' },
    );
    // Rejected elsewhere: the list is read again and the ticket leaves the inbox.
    (await nextRequest(controller, '/api/tickets')).flush(
      page([ticket({ status: 'rejected', decided_by: 'user:usr_t' })]),
    );
    await tick();
    fixture.detectChanges();
    expect(error).toHaveBeenCalled();
    const [message, title] = error.mock.calls[0];
    expect(`${title ?? ''} ${message}`).toContain('This was not done');
    expect(el.querySelectorAll('article.ticket').length).toBe(0);
  });

  it('sends one rejection for a double tap on the sheet (REQ-UX-MONEY-12)', async () => {
    const el = await render([ticket()]);
    button(el, 'Reject').click();
    await tick();
    fixture.detectChanges();
    const dialog = el.querySelector('dialog')!;
    const area = dialog.querySelector<HTMLTextAreaElement>('textarea')!;
    area.value = 'not today';
    area.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    const submit = [...dialog.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent!.trim() === 'Reject',
    )!;
    submit.click();
    submit.click();
    await tick();
    fixture.detectChanges();
    // The row's Reject is off until the answer.
    expect(button(el, 'Reject').getAttribute('aria-disabled')).toBe('true');
    const reqs = controller.match('/api/tickets/tkt_0000000000000001/reject');
    expect(reqs.length).toBe(1);
    reqs[0].flush(ticket({ status: 'rejected', decision_reason: 'not today' }));
    await tick();
  });

  it('holds suggested orders in the same inbox, with one count (F9)', async () => {
    const count = TestBed.inject(TicketCountService);
    const el = await render([ticket()], [draft(), draft({ id: 'od_2', status: 'placed' })]);
    expect(el.textContent).toContain('2 orders wait for you');
    expect(el.querySelector('#approvals-tab-waiting .badge')!.textContent!.trim()).toBe('2');
    const headings = [...el.querySelectorAll('h2')].map((h) => h.textContent!.trim());
    expect(headings.some((h) => h.startsWith('From strategies you follow'))).toBe(true);
    expect(headings.some((h) => h.startsWith('Suggested orders'))).toBe(true);
    expect(el.querySelector('app-suggested-orders')!.textContent).toContain('Suggested by');
    expect(count.waiting()).toBe(2);
    el.querySelector<HTMLButtonElement>('#approvals-tab-history')!.click();
    fixture.detectChanges();
    expect(el.querySelector('app-suggested-orders')!.textContent).toContain('Placed');
  });

  it('shows only suggested orders when no strategy ticket waits', async () => {
    const el = await render([], [draft()]);
    expect(el.textContent).toContain('1 order waits for you');
    expect(el.textContent).not.toContain('Nothing waits for you');
    expect(el.textContent).not.toContain('From strategies you follow');
  });

  it('moves between the tabs with the arrow keys', async () => {
    const el = await render([]);
    const waiting = el.querySelector<HTMLButtonElement>('#approvals-tab-waiting')!;
    waiting.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }));
    fixture.detectChanges();
    expect(el.querySelector('#approvals-tab-history')!.getAttribute('aria-selected')).toBe('true');
    expect(el.querySelector('[role="tabpanel"]')!.getAttribute('aria-labelledby')).toBe(
      'approvals-tab-history',
    );
  });

  it('shows when, how and why you decided, for as far back as you ask (REQ-UX-AUDIT-3)', async () => {
    const day = 24 * 3600 * 1000;
    const ago = (days: number) => new Date(Date.now() - days * day).toISOString();
    const el = await render([
      ticket({
        id: 'tkt_new',
        status: 'filled',
        decided_by: 'user:u',
        decided_at: ago(5),
        decided_with: 'code',
        decision_reason: 'fits the plan',
      }),
      ticket({
        id: 'tkt_old',
        ticker: 'MSFT.US',
        status: 'rejected',
        decided_by: 'user:u',
        decided_at: ago(800),
        decision_reason: 'too late',
      }),
    ]);
    button(el, 'History').click();
    fixture.detectChanges();
    const rows = () => [...el.querySelectorAll('tbody tr')].map((r) => r.textContent!);
    // Everything shows at first: nothing is ever deleted.
    expect(rows().some((r) => r.includes('AAPL.US') && r.includes('With a fresh code'))).toBe(true);
    expect(rows().some((r) => r.includes('fits the plan'))).toBe(true);
    expect(rows().some((r) => r.includes('MSFT.US') && r.includes('too late'))).toBe(true);
    [...el.querySelectorAll<HTMLButtonElement>('.history-range [role="radio"]')]
      .find((b) => b.textContent!.trim() === '90 days')!
      .click();
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    expect(rows().some((r) => r.includes('MSFT.US'))).toBe(false);
    expect(rows().some((r) => r.includes('AAPL.US'))).toBe(true);
  });

  it('says No access for a ticket that is not among yours (REQ-UX-NAV-13)', async () => {
    linkTo('tkt_other');
    const el = await render([ticket()]);
    expect(el.textContent).toContain('No access');
    expect(el.textContent).not.toContain('AAPL.US');
  });

  it('an order decided elsewhere leaves the list within seconds (REQ-QUAL-LIFT-5)', async () => {
    const el = await render([ticket(), MSFT]);
    expect(el.querySelectorAll('article.ticket').length).toBe(2);
    serverSaysMoved('tickets');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/tickets')).flush(
      page([ticket({ status: 'approved' }), MSFT]),
    );
    await tick();
    fixture.detectChanges();
    expect(el.querySelectorAll('article.ticket').length).toBe(1);

    // A suggested order is its own read: only that one is asked for.
    serverSaysMoved('drafts');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/orders/drafts')).flush(page([draft()]));
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('AAA.US');
  });
});
