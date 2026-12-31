import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { OrderSyncView, OrderView, HaltView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { auditTable } from '../../shared/ui/data-table/table-audit';
import {
  type FakeConsoleEvents,
  fakeConsoleEvents,
  provideFakeConsoleEvents,
} from '../../../testing/console-events';
import { nextRequest, tick } from '../../../testing/http';
import { refreshFails } from '../../../testing/refresh';
import { setTickers } from '../../../testing/ticker-field';
import { TcaService } from '../../api/tca.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { book } from '../../../testing/portfolio-fixtures';
import { SessionService } from '../../core/auth/session.service';
import { OrdersListPage, oldestDay } from './orders-list.page';
import { pageThrough } from './server-paging.testing';

function order(i: number): OrderView {
  return {
    mode: 'paper',
    live: false,
    client_id: `2026-09-25:momentum-v3:T${i}.US:buy`,
    ticker: `T${i}.US`,
    side: i % 2 ? 'sell' : 'buy',
    quantity: 10 + i,
    status: 'filled',
    order_type: 'market',
    limit_price: null,
    broker_order_id: null,
    strategy_id: 'momentum-v3',
    strategy_name: null,
    tick_id: 't1',
    created_at: '2026-09-25T20:45:00Z',
    updated_at: '2026-09-25T20:45:00Z',
  };
}

describe('OrdersListPage', () => {
  let controller: HttpTestingController;
  let journal: ReturnType<typeof vi.fn>;
  let events: FakeConsoleEvents;

  beforeEach(() => {
    events = fakeConsoleEvents();
    journal = vi.fn(async () => ({
      items: [{ client_id: '2026-09-25:momentum-v3:T0.US:buy', shortfall: { is_cost: 1.25 } }],
      total: 1,
      limit: 200,
      offset: 0,
    }));
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: TcaService, useValue: { journal } },
        provideFakeConsoleEvents(events),
      ],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  async function render(items: OrderView[], total = items.length) {
    const fixture = TestBed.createComponent(OrdersListPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/orders')).flush({
      items,
      total,
      limit: 50,
      offset: 0,
    });
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('names the strategy by its title or a readable name, never the raw id', async () => {
    const { el } = await render([
      { ...order(1), strategy_id: 'starter_trend', strategy_name: 'Starter: trend following' },
      { ...order(2), strategy_id: 'breakout_1a2b3c4d' },
    ]);
    expect(el.textContent).toContain('Starter: trend following');
    expect(el.textContent).toContain('Breakout 1a2b');
    expect(el.textContent).not.toContain('starter_trend');
    expect(el.textContent).not.toContain('breakout_1a2b3c4d');
  });

  it('keeps the orders when a refresh fails, and says how old they are', async () => {
    const { fixture, el } = await render([order(1), order(2)]);
    await refreshFails(fixture, controller, '/api/orders');
    expect(el.textContent).toContain('T1.US');
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(el.querySelector('app-refresh-note')!.textContent).toContain('Could not refresh');
  });

  it('Next twice loads offset 50 then 100 and the range reads 101–150', async () => {
    const run = await pageThrough(OrdersListPage, '/api/orders', 50, order);
    expect(run.offsets).toEqual([0, 50, 100]);
    expect(run.range).toBe('101–150 of 250');
    // The previous page stays on screen while the next one loads.
    expect(run.keptRowsWhileLoading).toEqual([true, true]);
  });

  it('links each order to its detail and shows sides as tags, with no client id column', async () => {
    const { el } = await render([order(0), order(1)]);
    const headers = [...el.querySelectorAll('th')].map((th) => th.textContent?.trim());
    expect(headers.join(' ')).not.toContain('Client id');
    const link = el.querySelector<HTMLAnchorElement>('td.cell-title a')!;
    expect(link.textContent?.trim()).toBe('T0.US');
    // The order opens under Orders, so the nav keeps its place (F17).
    expect(link.getAttribute('href')).toBe('/orders/2026-09-25:momentum-v3:T0.US:buy');
    const tags = [...el.querySelectorAll('app-side-tag')].map((t) => t.textContent?.trim());
    expect(tags).toEqual(['BBuy', 'SSell']);
    // No column repeats "View run": the run is in each row's detail.
    expect(el.textContent).not.toContain('View run');
    expect(auditTable(el)).toEqual([]);
    // Server mode: headers are not sort buttons.
    expect(el.querySelector('th button.sort')).toBeNull();
  });

  it('keeps the time on the phone card and hides the price instead (UX-57)', async () => {
    const { el } = await render([order(0)]);
    const cell = (label: string) => el.querySelector(`td[data-label="${label}"]`)!;
    expect(cell('Created').classList).not.toContain('hide-phone');
    // No order here has a limit or stop: the column waits in the detail.
    expect(el.querySelector('td[data-label="Limit or stop"]')).toBeNull();
  });

  it('says what a protective stop does, in plain words', async () => {
    const stop: OrderView = {
      ...order(1),
      client_id: '2026-09-25:momentum-v3:T1.US:buy:stop',
      side: 'sell',
      order_type: 'stop',
      stop_price: 90.5,
      time_in_force: 'gtc',
      protective: true,
      status: 'pending',
      state: 'accepted',
    };
    const { el } = await render([stop, order(0)]);
    const tags = [...el.querySelectorAll('.stop-tag')].map((t) => t.textContent ?? '');
    expect(tags.length).toBe(1);
    expect(tags[0]).toContain('Protective stop:');
    expect(tags[0]).toContain('Sells if the price falls to');
    expect(tags[0]).toContain('90.50');
    expect(tags[0]).toContain('until the position closes');
    const price = el.querySelector('td[data-label="Limit or stop"]')!;
    expect(price.textContent).toContain('Stop');
    expect(el.textContent).toContain('Working');
  });

  it('lists approved orders that are not sent yet, and says where they go (REQ-EXEC-TKT-20)', async () => {
    const { fixture, el } = await render([order(0)]);
    const req = await nextRequest(controller, '/api/tickets');
    expect(req.request.urlWithParams).toContain('status=approved');
    req.flush({
      items: [
        {
          id: 'tk1',
          portfolio_id: 'pf_1',
          ticker: 'AAA.US',
          side: 'buy',
          quantity: 5,
          notional: 100,
          currency: 'USD',
          status: 'approved',
          sends_to: 'none',
          submit_after: '2026-12-07T13:40:00Z',
          expires_at: '2026-12-07T14:00:00Z',
          decided_by: 'user:usr_1',
        },
      ],
      total: 1,
      limit: 200,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    const block = el.querySelector('app-approved-orders')!;
    expect(block.textContent).toContain('Approved, not sent yet');
    expect(block.textContent).toContain('AAA.US');
    expect(block.textContent).toContain('no broker connected, so nothing is sent');
  });

  it('reads both lists again when a ticket moves, so a sent order is never in neither', async () => {
    const { fixture } = await render([order(0)]);
    const none = { items: [], total: 0, limit: 200, offset: 0 };
    (await nextRequest(controller, '/api/tickets')).flush(none);
    await tick();
    events.emit('tickets');
    fixture.detectChanges();
    await nextRequest(controller, '/api/tickets');
    await nextRequest(controller, '/api/orders');
  });

  async function withSync(sync: Partial<OrderSyncView>) {
    const { fixture, el } = await render([order(0)]);
    (await nextRequest(controller, '/api/orders/broker-sync')).flush({
      portfolio_id: 'pf_1',
      at_broker: true,
      last_sync_at: null,
      stale: false,
      unknown: [],
      ...sync,
    });
    await tick();
    fixture.detectChanges();
    return el;
  }

  it('flags orders in an unknown state first, with what Stonks does (REQ-EXEC-ORD-13)', async () => {
    const el = await withSync({
      unknown: [
        {
          client_id: 'lost',
          ticker: 'UP.US',
          side: 'buy',
          quantity: 3,
          created_at: '2026-09-25T20:45:00Z',
        },
      ],
    });
    const flag = el.querySelector('app-order-sync .unknown')!;
    expect(flag.textContent).toContain('1 order has an unknown state at the broker');
    expect(flag.textContent).toContain('asks the broker again at every check');
    const link = flag.querySelector('a')!;
    expect(link.textContent).toContain('Buy 3 UP.US');
    expect(link.getAttribute('href')).toBe('/orders/lost');
    const table = el.querySelector('app-orders-table')!;
    expect(flag.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('shows the last broker sync only when it is stale (REQ-EXEC-ORD-13)', async () => {
    const el = await withSync({ stale: true, last_sync_at: '2026-09-25T20:45:00Z' });
    expect(el.querySelector('app-order-sync .stale')?.textContent).toContain('Last broker sync');
  });

  it('says nothing about the broker while the list is fresh', async () => {
    const el = await withSync({ last_sync_at: '2026-09-25T20:45:00Z' });
    expect(el.querySelector('app-order-sync')?.textContent?.trim()).toBe('');
  });

  it('keeps the orders on screen when the sync read fails', async () => {
    const { fixture, el } = await render([order(0)]);
    (await nextRequest(controller, '/api/orders/broker-sync')).flush(null, {
      status: 500,
      statusText: 'Server error',
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('app-orders-table')).not.toBeNull();
    expect(el.querySelector('app-error-state')).toBeNull();
  });

  it('says where orders come from, in trader words', async () => {
    vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(true);
    const { el } = await render([]);
    const text = el.textContent ?? '';
    expect(text).toContain('No orders yet');
    expect(text).toContain('or when you place one by hand');
    expect(text).not.toMatch(/stonks |tick runs/);
    // REQ-EXEC-ORD-13: the empty list links to the order ticket.
    const place = el.querySelector<HTMLAnchorElement>('a[href="/orders/new"]');
    expect(place?.textContent?.trim()).toBe('Place a paper order');
    // The tabs already lead to runs: no repeats (F36).
    expect(el.querySelector('a[href="/orders/ticks"]')).toBeNull();
    // No box to type a run id in (PO-09).
    expect(el.querySelector('#f-tick')).toBeNull();
  });

  it('says By hand for a manual order and names the caption plainly (PO-10)', async () => {
    const { el } = await render([
      { ...order(0), origin: 'manual', strategy_id: null, tick_id: null },
      order(1),
    ]);
    expect(el.querySelector('caption')?.textContent).toContain(
      'Orders from trading runs and by hand',
    );
    const strategies = [...el.querySelectorAll('td[data-label="Strategy"]')].map((td) =>
      td.textContent?.trim(),
    );
    expect(strategies).toContain('By hand');
  });

  it('picks a strategy by name from the followed ones (PO-09)', async () => {
    const { fixture, el } = await render([order(0)]);
    (await nextRequest(controller, '/api/subscriptions')).flush({
      items: [{ id: 's1', strategy_id: 'breakout_1a2b3c4d', portfolio_id: null }],
      total: 1,
      limit: 500,
      offset: 0,
    });
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    const select = el.querySelector<HTMLSelectElement>('select#f-strategy')!;
    const labels = [...select.options].map((o) => o.textContent?.trim());
    expect(labels).toEqual(['Any strategy', 'Breakout 1a2b']);
  });

  it('shows a run from a link as a chip with a clear button', async () => {
    const fixture = TestBed.createComponent(OrdersListPage);
    fixture.componentRef.setInput('tick', 't1');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/orders')).flush({
      items: [],
      total: 0,
      limit: 50,
      offset: 0,
    });
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    const el = fixture.nativeElement as HTMLElement;
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    expect(el.querySelector('.chip')?.textContent).toContain('One trading run');
    el.querySelector<HTMLButtonElement>('.chip-clear')!.click();
    expect(navigate).toHaveBeenCalledWith(
      [],
      expect.objectContaining({ queryParams: { tick: null } }),
    );
  });

  it('shows what each order cost, from the journal since the oldest one shown (F16)', async () => {
    const { el } = await render([order(0), order(1)]);
    expect(journal).toHaveBeenCalledWith(
      expect.objectContaining({ since: '2026-09-25', limit: 200 }),
    );
    const costs = [...el.querySelectorAll('td[data-label="Cost"]')].map((td) =>
      td.textContent?.trim(),
    );
    expect(costs[0]).toContain('1.25');
    // The one empty mark, read out as Not available (F115).
    expect(costs[1]).toBe('–Not available');
    expect(
      oldestDay([{ created_at: '2026-09-25T20:45:00Z' }, { created_at: '2026-09-20T01:00:00Z' }]),
    ).toBe('2026-09-20');
  });

  it('offers four status pills that filter by groups (F130)', async () => {
    const { el } = await render([order(0)]);
    const pills = [...el.querySelectorAll('.filter-pill')].map((b) => b.textContent?.trim());
    expect(pills).toEqual(['All', 'Working', 'Filled', 'Not filled']);
  });

  it('asks the server for a status group and an origin from the URL', async () => {
    const fixture = TestBed.createComponent(OrdersListPage);
    fixture.componentRef.setInput('status', 'working');
    fixture.componentRef.setInput('origin', 'manual');
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/orders');
    const url = decodeURIComponent(req.request.urlWithParams);
    expect(url).toContain('status=pending,submitted,partially_filled');
    expect(url).toContain('origin=manual');
    req.flush({ items: [], total: 0, limit: 50, offset: 0 });
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('#orders-title')?.textContent).toContain('Your orders by hand');
    expect(el.querySelector<HTMLSelectElement>('#f-origin')?.value).toBe('manual');
  });

  it('offers Change and Cancel on working orders placed by hand only', async () => {
    vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(true);
    const { el } = await render([
      { ...order(0), origin: 'manual', status: 'pending', strategy_id: null, tick_id: null },
      { ...order(1), status: 'pending' },
    ]);
    const buttons = [...el.querySelectorAll('td[data-label="Actions"] button')].map((b) =>
      b.textContent?.trim(),
    );
    expect(buttons).toEqual(['Change the order for T0.US', 'Cancel the order for T0.US']);
  });

  it('turns Change off while trading is stopped, and leaves Cancel (REQ-UX-STATE-4)', async () => {
    vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(true);
    const ctx = TestBed.inject(PortfolioContextService);
    const mine = book({ id: 'pf_1', name: 'Main book', is_default: true });
    vi.spyOn(ctx, 'current').mockReturnValue(mine);
    TestBed.inject(HaltStateService).add({
      id: 1,
      kind: 'kill',
      scope: 'portfolio',
      portfolio_id: 'pf_1',
      halt: 'all',
      active: true,
      reason: 'Odd fills.',
      tripped_by: 'system',
      tripped_at: '2026-12-11T15:39:00Z',
    } as HaltView);
    const { el } = await render([
      {
        ...order(0),
        portfolio_id: 'pf_1',
        origin: 'manual',
        status: 'pending',
        strategy_id: null,
        tick_id: null,
      },
    ]);
    const [change, cancel] = [
      ...el.querySelectorAll<HTMLButtonElement>('td[data-label="Actions"] button'),
    ];
    expect(change.disabled).toBe(true);
    expect(change.textContent).toContain('Trading is stopped for Main book.');
    expect(cancel.disabled).toBe(false);
  });

  it('writes a filter to the URL', async () => {
    const { fixture } = await render([order(0)]);
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    setTickers(fixture, 'f-ticker', ['AAPL.US']);
    expect(navigate).toHaveBeenCalledWith(
      [],
      expect.objectContaining({ queryParams: { ticker: 'AAPL.US' } }),
    );
  });
});
