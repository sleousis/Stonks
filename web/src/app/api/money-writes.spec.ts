import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { nextRequest } from '../../testing/http';
import { ToastService } from '../core/notify/toast.service';
import { CashFlowsService } from './cash-flows.service';
import type { ManualOrderRequest } from './models';
import { ManualOrdersService } from './manual-orders.service';
import { OrderDraftsService } from './order-drafts.service';
import { provideApi } from './provide-api';

/**
 * A write that moves money shows its failures on its own page. When nobody
 * knows whether it went through, a toast says so too: the page may be out of
 * sight or gone, and the same order must not be placed twice (REQ-UX-RESIL-9).
 */
describe('a money write whose result is not known', () => {
  let controller: HttpTestingController;
  let toasts: ToastService;

  beforeEach(() => {
    sessionStorage.clear();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    toasts = TestBed.inject(ToastService);
  });

  const order = {
    ticker: 'AAPL.US',
    side: 'buy',
    quantity: 5,
    order_type: 'market',
    reason: 'test',
    portfolio_id: 'pf_1',
  } as ManualOrderRequest;

  const drop = (req: TestRequest) =>
    req.error(new ProgressEvent('error'), { status: 0, statusText: 'Unknown Error' });

  /** The connection drops on the write, and Stonks is asked what became of it. */
  async function lose(write: Promise<unknown>, url: string): Promise<TestRequest> {
    write.catch(() => undefined);
    const sent = await nextRequest(controller, url, 'POST');
    // Only the console knows these markers.
    expect(sent.request.headers.keys().filter((k) => /^x-stonks-/i.test(k))).toEqual([]);
    drop(sent);
    const key = sent.request.headers.get('Idempotency-Key')!;
    return controller.expectOne(`/api/requests/${key}`);
  }

  const said = () => toasts.toasts().map((t) => [t.tone, t.message] as const);

  it('an order says so in a toast when Stonks cannot be asked either', async () => {
    const placed = TestBed.inject(ManualOrdersService).place(order);
    drop(await lose(placed, '/api/orders/manual'));
    await expect(placed).rejects.toMatchObject({ code: 'write_unknown' });
    expect(said()).toHaveLength(1);
    expect(said()[0][0]).toBe('error');
    expect(said()[0][1]).toContain('it is not known whether this went through');
  });

  it('an order Stonks still works on says so too', async () => {
    const placed = TestBed.inject(ManualOrdersService).place(order);
    (await lose(placed, '/api/orders/manual')).flush({
      state: 'running',
      status: null,
      body: null,
    });
    await expect(placed).rejects.toMatchObject({ code: 'write_running' });
    expect(said()[0][1]).toContain('Stonks got this and is still working on it');
  });

  it('an approved suggestion and a recorded deposit do the same', async () => {
    const approved = TestBed.inject(OrderDraftsService).approve('d1');
    drop(await lose(approved, '/api/orders/drafts/d1/approve'));
    await expect(approved).rejects.toMatchObject({ code: 'write_unknown' });
    expect(said()).toHaveLength(1);
    toasts.dismiss(toasts.toasts()[0].id);

    const recorded = TestBed.inject(CashFlowsService).record('pf_1', {
      amount: 100,
      currency: 'USD',
    } as Parameters<CashFlowsService['record']>[1]);
    drop(await lose(recorded, '/api/portfolios/pf_1/cash-flows'));
    await expect(recorded).rejects.toMatchObject({ code: 'write_unknown' });
    expect(said()).toHaveLength(1);
  });

  it('a known answer stays on the page: refused, or never received', async () => {
    const orders = TestBed.inject(ManualOrdersService);
    const refused = orders.place(order);
    refused.catch(() => undefined);
    (await nextRequest(controller, '/api/orders/manual', 'POST')).flush(
      { title: 'Conflict', status: 409, detail: 'trading is stopped', code: 'order_refused' },
      { status: 409, statusText: 'Conflict' },
    );
    await expect(refused).rejects.toMatchObject({ code: 'order_refused' });
    const lost = orders.place(order);
    (await lose(lost, '/api/orders/manual')).flush({ state: 'unknown', status: null, body: null });
    await expect(lost).rejects.toMatchObject({ code: 'write_not_received' });
    expect(said()).toEqual([]);
  });
});
