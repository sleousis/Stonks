import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';
import { Component, input } from '@angular/core';

import type { OrderView, TickRunWithOrders } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { auditTable } from '../../shared/ui/data-table/table-audit';
import { nextRequest, tick } from '../../../testing/http';
import { WhyNotPanel } from '../../shared/ui/why-not-panel';
import { TickDetailPage } from './tick-detail.page';

/** The why-not panel has its own spec; here only what the run hands it. */
@Component({ selector: 'app-why-not-panel', template: 'Why not' })
class WhyNotPanelStub {
  readonly tickId = input<string | null>(null);
}

const ORDER: OrderView = {
  mode: 'paper',
  live: false,
  client_id: '2026-09-25:momentum-v3:AAPL.US:buy',
  broker_order_id: null,
  created_at: '2026-09-25T21:00:01Z',
  updated_at: '2026-09-25T21:00:02Z',
  limit_price: null,
  order_type: 'market',
  quantity: 10,
  side: 'buy',
  status: 'rejected',
  strategy_id: 'momentum-v3',
  strategy_name: null,
  tick_id: 't1',
  ticker: 'AAPL.US',
};

const TICK: TickRunWithOrders = {
  id: 't1',
  started_at: '2026-09-25T21:00:00Z',
  finished_at: '2026-09-25T21:00:04Z',
  status: 'partial',
  orders: [{ ...ORDER, status_reason: 'insufficient buying power' }],
  summary: {
    winner_strategy_id: 'momentum-v3',
    winner_expected_return: 0.012,
    orders_placed: 1,
    fills: 0,
    risk_adjustments: [
      {
        ticker: 'AAPL.US',
        side: 'buy',
        rule: 'max_position_weight',
        original_quantity: 40,
        adjusted_quantity: 10,
        reason: 'position would exceed 10% of value',
      },
    ],
    shadow: [
      {
        strategy_id: 'value-v1',
        strategy_name: null,
        status: 'evaluated',
        decisions: 3,
        fills: 2,
        total_value: 101_000,
      },
      { strategy_id: 'broken-v0', strategy_name: null, status: 'failed', error: 'KeyError: close' },
    ],
  },
};

describe('TickDetailPage', () => {
  let fixture: ComponentFixture<TickDetailPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [TickDetailPage],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    TestBed.overrideComponent(TickDetailPage, {
      remove: { imports: [WhyNotPanel] },
      add: { imports: [WhyNotPanelStub] },
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(TickDetailPage);
    fixture.componentRef.setInput('id', 't1');
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => controller.verify());

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(5);
      fixture.detectChanges();
    }
  }

  it('shows the decision, risk adjustments, orders with reasons and shadow outcomes', async () => {
    (await nextRequest(controller, '/api/ticks/t1')).flush(TICK);
    const fills = await nextRequest(controller, '/api/orders/fills');
    expect(fills.request.urlWithParams).toContain('tick_id=t1');
    fills.flush({ items: [], total: 0, limit: 200, offset: 0 });
    await settle();

    const text = el.textContent ?? '';
    expect(text).toContain('momentum-v3');
    expect(text).toContain('+1.20%');

    const risk = el.querySelector('section[aria-labelledby="risk-title"]');
    expect(risk?.textContent).toContain('Max position weight');
    // the rule's sentence sits in the row detail, not in a cell
    expect(risk?.textContent).not.toContain('position would exceed 10% of value');
    risk!.querySelector<HTMLButtonElement>('button[aria-expanded]')!.click();
    fixture.detectChanges();
    expect(risk?.textContent).toContain('position would exceed 10% of value');

    const orders = el.querySelector('section[aria-labelledby="tick-orders-title"]');
    expect(orders?.querySelector('app-status-pill')?.getAttribute('data-tone')).toBe('negative');
    expect(orders?.textContent).toContain('insufficient buying power');

    const shadow = el.querySelector('section[aria-labelledby="shadow-title"]');
    expect(shadow?.textContent).toContain('value-v1');
    const toggles = [...shadow!.querySelectorAll<HTMLButtonElement>('button[aria-expanded]')];
    const broken = toggles.find((b) => /broken/i.test(b.getAttribute('aria-label') ?? ''));
    (broken ?? toggles.at(-1))!.click();
    fixture.detectChanges();
    expect(shadow?.textContent).toContain('KeyError: close');
  });

  it('asks why each ticker traded or not on this run (F68)', async () => {
    (await nextRequest(controller, '/api/ticks/t1')).flush(TICK);
    (await nextRequest(controller, '/api/orders/fills')).flush({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
    });
    await settle();
    const panel = fixture.debugElement.query(By.directive(WhyNotPanelStub));
    expect(panel.componentInstance.tickId()).toBe('t1');
  });

  it('names live account rule adjustments and shows the fine order state', async () => {
    (await nextRequest(controller, '/api/ticks/t1')).flush({
      ...TICK,
      orders: [{ ...ORDER, status: 'pending', state: 'unknown' }],
      summary: {
        ...TICK.summary,
        risk_adjustments: [
          {
            ticker: 'AAPL.US',
            side: 'buy',
            rule: 'account_rules.settled_cash',
            original_quantity: 40,
            adjusted_quantity: 12,
            reason: 'only 1,200 USD of settled cash',
          },
          {
            ticker: 'MSFT.US',
            side: 'buy',
            rule: 'price_band',
            original_quantity: 5,
            adjusted_quantity: 0,
            reason: 'price moved 4% since the decision',
          },
        ],
      },
    });
    (await nextRequest(controller, '/api/orders/fills')).flush({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
    });
    await settle();

    const risk = el.querySelector('section[aria-labelledby="risk-title"]');
    expect(risk?.textContent).toContain('Account rule: Settled cash only');
    expect(risk?.textContent).toContain('Price band');
    const orders = el.querySelector('section[aria-labelledby="tick-orders-title"]');
    expect(orders?.textContent).toContain('Outcome unknown');
  });

  it('marks a dry run in the header, and never says shadow', async () => {
    (await nextRequest(controller, '/api/ticks/t1')).flush({
      ...TICK,
      summary: { ...TICK.summary, dry_run: true },
    });
    (await nextRequest(controller, '/api/orders/fills')).flush({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
    });
    await settle();
    expect(el.querySelector('.detail-head')?.textContent).toContain('Dry run');
    expect(el.textContent).not.toMatch(/shadow|\bticks?\b/i);
    expect(el.textContent).not.toContain('evaluated');
    expect(el.textContent).toContain('Test books');
    expect(el.textContent).not.toMatch(/paper trading strateg/i);
  });

  it('stamps a live run LIVE in the header', async () => {
    (await nextRequest(controller, '/api/ticks/t1')).flush({
      ...TICK,
      summary: { ...TICK.summary, dry_run: false, broker_mode: 'live' },
    });
    (await nextRequest(controller, '/api/orders/fills')).flush({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
    });
    await settle();
    expect(el.querySelector('.detail-head app-mode-stamp')?.textContent).toContain('LIVE');
  });

  it('names the run by its trading day and keeps the time and id as secondary text', async () => {
    (await nextRequest(controller, '/api/ticks/t1')).flush(TICK);
    (await nextRequest(controller, '/api/orders/fills')).flush({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
    });
    await settle();
    const h2 = el.querySelector('.detail-head h2')?.textContent ?? '';
    // an old run without its trading day reads by the time it ran
    expect(h2).toContain('Trading run of');
    expect(h2).not.toContain('t1');
    // The id is for support: behind a disclosure, never in the visible line.
    expect(el.querySelector('.run-id details')?.textContent).toContain('t1');
    const risk = el.querySelector('section[aria-labelledby="risk-title"]');
    expect(risk?.querySelector('app-side-tag')?.textContent).toContain('Buy');
    expect(el.querySelector('.back-link')?.textContent).toContain('All trading runs');
  });

  it('heads the run with its trading day and leaves out an empty reason', async () => {
    (await nextRequest(controller, '/api/ticks/t1')).flush({ ...TICK, as_of: '2026-09-25' });
    (await nextRequest(controller, '/api/orders/fills')).flush({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
    });
    await settle();
    expect(el.querySelector('.detail-head h2')?.textContent).toContain(
      'Trading run for 2026-09-25',
    );
    expect(el.querySelector('.run-id')?.textContent).toContain('Ran');
    const terms = [...el.querySelectorAll('dl.facts dt')].map((d) => d.textContent?.trim());
    expect(terms).not.toContain('Reason');
    expect(auditTable(el)).toEqual([]);
  });

  it('shows a link when total > items', async () => {
    (await nextRequest(controller, '/api/ticks/t1')).flush(TICK);
    const items = Array.from({ length: 200 }, (_, i) => ({
      id: i,
      order_client_id: `o${i}`,
      ticker: 'AAPL.US',
      quantity: 1,
      price: 100,
      fee: 0,
      tick_id: 't1',
      filled_at: '2026-09-25T21:00:03Z',
    }));
    (await nextRequest(controller, '/api/orders/fills')).flush({
      items,
      total: 340,
      limit: 200,
      offset: 0,
    });
    await settle();
    const fills = el.querySelector('section[aria-labelledby="tick-fills-title"]')!;
    const link = fills.querySelector<HTMLAnchorElement>('.panel-head a')!;
    expect(link.textContent).toContain('200 of 340');
    expect(link.getAttribute('href')).toBe('/orders/fills?tick=t1');
    expect(fills.querySelector('td a[href="/orders/o0"]')?.textContent).toContain('AAPL.US');
  });

  it('shows no cap link when every fill fits', async () => {
    (await nextRequest(controller, '/api/ticks/t1')).flush(TICK);
    (await nextRequest(controller, '/api/orders/fills')).flush({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
    });
    await settle();
    const fills = el.querySelector('section[aria-labelledby="tick-fills-title"]')!;
    expect(fills.querySelector('.panel-head a')).toBeNull();
  });

  it('names the exit strategy when no candidate qualified', async () => {
    (await nextRequest(controller, '/api/ticks/t1')).flush({
      ...TICK,
      orders: [],
      summary: { winner_strategy_id: null, reason: 'no_candidates', exit_strategy_id: 'value-v1' },
    });
    (await nextRequest(controller, '/api/orders/fills')).flush({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
    });
    await settle();

    expect(el.textContent).toContain('Exit strategy');
    expect(el.textContent).toContain('Exited positions of');
    expect(el.textContent).toContain('No candidates');
  });

  it('says the run state in words, splits the start time, and shows no winner in plain words', async () => {
    (await nextRequest(controller, '/api/ticks/t1')).flush({
      ...TICK,
      status: 'ok',
      summary: { orders_placed: 0, fills: 0 },
    });
    (await nextRequest(controller, '/api/orders/fills')).flush({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
    });
    await settle();
    const pill = el.querySelector('.detail-head app-status-pill');
    expect(pill?.textContent).toContain('Done');
    expect(pill?.textContent).not.toContain('ok');
    const tiles = [...el.querySelectorAll('app-stat-tile')];
    const started = tiles.find((t) => t.textContent?.includes('Started'))!;
    expect(started.querySelector('.value')?.textContent?.trim()).not.toContain(':');
    expect(started.querySelector('.detail')?.textContent).toContain('took');
    const winner = tiles.find((t) => t.textContent?.includes('Winner'))!;
    expect(winner.classList.contains('featured')).toBe(false);
    expect(winner.textContent).toContain('No winner');
    // The back link draws its chevron, no unicode arrow.
    const back = el.querySelector('.back-link')!;
    expect(back.querySelector('svg')).not.toBeNull();
    expect(back.textContent).not.toContain('←');
  });
});
