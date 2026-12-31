import type { Mock } from 'vitest';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, computed, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { OrderView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { answerDialog, confirmButton, dialogForm } from '../../../testing/status-dialog';
import { ManualOrderActions, canChange, isWorking } from './manual-order-actions';

function order(over: Partial<OrderView> = {}): OrderView {
  return {
    mode: 'paper',
    live: false,
    client_id: 'mk1',
    ticker: 'AAA.US',
    side: 'buy',
    quantity: 10,
    status: 'pending',
    order_type: 'limit',
    limit_price: 24,
    asked_order_type: 'limit',
    asked_limit_price: 24,
    broker_order_id: null,
    strategy_id: null,
    strategy_name: null,
    tick_id: null,
    origin: 'manual',
    created_at: '2026-09-25T20:45:00Z',
    updated_at: '2026-09-25T20:45:00Z',
    ...over,
  };
}

@Component({
  imports: [ManualOrderActions],
  template: `
    <app-manual-order-actions #actions (changed)="changed = changed + 1" />
    <button type="button" class="do-change" (click)="actions.change(order)">Change</button>
    <button type="button" class="do-cancel" (click)="actions.cancel(order)">Cancel</button>
  `,
})
class Host {
  order = order();
  changed = 0;
}
describe('ManualOrderActions', () => {
  let fixture: ComponentFixture<Host>;
  let http: HttpTestingController;
  let ensure: Mock<(reason?: string) => Promise<boolean>>;

  beforeEach(() => {
    ensure = vi.fn(async () => true);
    const current = signal(book({ id: 'pf_1', name: 'Tess book' }));
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: PortfolioContextService,
          useValue: {
            current,
            live: computed(() => false),
            selectedId: computed(() => 'pf_1'),
            query: () => ({ portfolio_id: 'pf_1' }),
          },
        },
        { provide: StepUpService, useValue: { ensure } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
  });

  afterEach(() => http.verify());

  async function settle() {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  async function render(o: OrderView = order()) {
    fixture = TestBed.createComponent(Host);
    fixture.componentInstance.order = o;
    fixture.detectChanges();
    await settle();
    return fixture.nativeElement as HTMLElement;
  }

  const byText = (el: HTMLElement, text: string) =>
    [...el.querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent?.trim().startsWith(text),
    );

  it('cancels a working order with a reason', async () => {
    const toast = vi.spyOn(TestBed.inject(ToastService), 'success');
    const el = await render();
    byText(el, 'Cancel')!.click();
    await settle();
    answerDialog(fixture, { reason: 'changed my mind' });
    const req = await nextRequest(http, '/api/orders/mk1/cancel', 'POST');
    expect(req.request.body).toEqual({ portfolio_id: 'pf_1', reason: 'changed my mind' });
    req.flush({ client_id: 'mk1', cancelled: true, status: 'cancelled' });
    await settle();
    expect(fixture.componentInstance.changed).toBe(1);
    expect(toast).toHaveBeenCalledWith('Cancelled the order for AAA.US.');
  });

  it('says a cancel is only requested while the broker still works the order', async () => {
    const info = vi.spyOn(TestBed.inject(ToastService), 'info');
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    const el = await render();
    byText(el, 'Cancel')!.click();
    await settle();
    answerDialog(fixture, { reason: 'changed my mind' });
    (await nextRequest(http, '/api/orders/mk1/cancel', 'POST')).flush({
      client_id: 'mk1',
      cancelled: true,
      status: 'pending',
    });
    await settle();
    expect(success).not.toHaveBeenCalled();
    expect(info).toHaveBeenCalledWith(expect.stringContaining('can still fill'));
  });

  it('asks to cancel a paper order without a red button, and a real-money one with it', async () => {
    const el = await render();
    byText(el, 'Cancel')!.click();
    await settle();
    const form = () => dialogForm(fixture.nativeElement as HTMLElement)!;
    expect(confirmButton(form()).classList).not.toContain('btn-danger');
    [...form().querySelectorAll('button')].find((b) => b.type === 'button')!.click();
    await settle();
    // The order says it is real money; the portfolio list may be older.
    fixture.componentInstance.order = order({ live: true });
    byText(el, 'Cancel')!.click();
    await settle();
    expect(confirmButton(form()).classList).toContain('btn-danger');
  });

  it('changes a working order and shows a refusal inside the sheet', async () => {
    const el = await render(order({ live: true }));
    byText(el, 'Change')!.click();
    await settle();
    expect(ensure).toHaveBeenCalled();
    const form = el.querySelector<HTMLFormElement>('app-order-change-sheet form')!;
    expect(form.textContent).toContain('LIVE');
    const qty = form.querySelector<HTMLInputElement>('#co-qty')!;
    expect(qty.value).toBe('10');
    qty.value = '50';
    qty.dispatchEvent(new Event('input'));
    const reason = form.querySelector<HTMLTextAreaElement>('#co-reason')!;
    reason.value = 'bigger';
    reason.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    form.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    const refused = await nextRequest(http, '/api/orders/mk1/change', 'POST');
    expect(refused.request.body).toMatchObject({
      quantity: 50,
      limit_price: 24,
      reason: 'bigger',
      allow_reduce: false,
    });
    refused.flush(
      {
        title: 'Conflict',
        status: 409,
        code: 'order_refused',
        detail: 'the risk rules allow 20 of the 50 asked for',
        risk_adjustments: [
          {
            rule: 'max_position_weight',
            ticker: 'AAA.US',
            side: 'buy',
            original_quantity: 50,
            adjusted_quantity: 20,
            reason: 'cap',
          },
        ],
      },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    const box = form.querySelector<HTMLInputElement>('app-order-refusal input[type="checkbox"]')!;
    box.click();
    fixture.detectChanges();
    form.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    const again = await nextRequest(http, '/api/orders/mk1/change', 'POST');
    expect(again.request.body.allow_reduce).toBe(true);
    again.flush({
      client_id: 'mk1.r1',
      portfolio_id: 'pf_1',
      ticker: 'AAA.US',
      side: 'buy',
      quantity: 20,
      requested_quantity: 50,
      order_type: 'limit',
      limit_price: 24,
      reference_price: 25,
      status: 'pending',
      live: true,
    });
    await settle();
    expect(el.querySelector('app-order-change-sheet form')).toBeNull();
  });
  it('says to read the orders again when the sheet closes after a refused change', async () => {
    // The server cancels the working order before it checks the new one.
    const el = await render();
    byText(el, 'Change')!.click();
    await settle();
    const form = el.querySelector<HTMLFormElement>('app-order-change-sheet form')!;
    const reason = form.querySelector<HTMLTextAreaElement>('#co-reason')!;
    reason.value = 'bigger';
    reason.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    form.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    (await nextRequest(http, '/api/orders/mk1/change', 'POST')).flush(
      { title: 'Conflict', status: 409, code: 'order_refused', detail: 'halted' },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    [...form.querySelectorAll('button')].find((b) => b.textContent?.includes('Keep'))!.click();
    await settle();
    expect(fixture.componentInstance.changed).toBe(1);
  });

  it('offers change and cancel only on working orders placed by hand', () => {
    expect(isWorking({ status: 'partially_filled' })).toBe(true);
    expect(isWorking({ status: 'cancelled' })).toBe(false);
    expect(canChange({ status: 'pending', origin: 'manual' })).toBe(true);
    expect(canChange({ status: 'pending', origin: 'strategy' })).toBe(false);
    expect(canChange({ status: 'filled', origin: 'manual' })).toBe(false);
  });
});
