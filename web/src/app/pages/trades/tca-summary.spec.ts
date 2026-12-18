import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { group, summary } from './tca.fixtures';
import { TcaSummary } from './tca-summary';

describe('TcaSummary', () => {
  let fixture: ComponentFixture<TcaSummary>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [TcaSummary],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(TcaSummary);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => controller.verify());

  function byOf(r: TestRequest): string | null {
    return new URL(r.request.urlWithParams, 'http://x').searchParams.get('by');
  }

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(5);
      fixture.detectChanges();
    }
  }

  /** Wait until the totals and the breakdown reads are both pending. */
  async function both(): Promise<TestRequest[]> {
    const found: TestRequest[] = [];
    for (let i = 0; i < 500 && found.length < 2; i++) {
      await tick(1);
      found.push(...controller.match((r) => r.url.split('?')[0] === '/api/tca/summary'));
    }
    expect(found.length).toBe(2);
    return found;
  }

  /** The two summary reads go out together; tell them apart by `by`. */
  async function flushSummaries(breakdownBy: string, groups = [group({ key: 'momentum-v3' })]) {
    const reqs = await both();
    for (const r of reqs) {
      const by = byOf(r);
      if (by === 'all') r.flush(summary());
      else {
        expect(by).toBe(breakdownBy);
        r.flush(summary({ by: by as 'strategy', groups }));
      }
    }
    await settle();
  }

  it('shows the headline figures and explains shortfall', async () => {
    await flushSummaries('strategy');
    const text = el.textContent ?? '';
    expect(text).toContain('Shortfall is the gap between the price when the order was decided');
    expect(text).toContain('+12.3 bps');
    expect(text).toContain('3 of 4');
    expect(text).toContain('75% filled');
    expect(text).toContain('14.84'); // 12.34 shortfall + 2.50 missed fills
    expect(text).not.toContain('$14.84'); // not converted: no currency is claimed
    expect(el.querySelector('table')?.textContent).toContain('momentum-v3');
  });

  it('shows money in the portfolio base currency, converted by the server', async () => {
    const base = {
      base_currency: 'EUR',
      groups_base: [{ key: 'all', filled_notional: 9000, is_cost: 10, opportunity_cost: 2 }],
    };
    const eur = { key: 'momentum-v3', filled_notional: 9000, is_cost: 10, opportunity_cost: 2 };
    for (const r of await both()) {
      const by = byOf(r);
      if (by === 'all') r.flush(summary(base));
      else
        r.flush(
          summary({
            by: 'strategy',
            groups: [group({ key: 'momentum-v3' })],
            base_currency: 'EUR',
            groups_base: [eur],
          }),
        );
    }
    await settle();
    const text = el.textContent ?? '';
    expect(text).toContain('€12.00');
    expect(text).not.toContain('$');
    expect(el.querySelector('table')?.textContent).toContain('€10.00');
  });

  it('asks for another grouping when the switch changes', async () => {
    await flushSummaries('strategy');
    const byTicker = Array.from(el.querySelectorAll<HTMLButtonElement>('[role=radio]')).find(
      (b) => b.textContent?.trim() === 'By ticker',
    )!;
    byTicker.click();
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/tca/summary');
    expect(byOf(req)).toBe('ticker');
    req.flush(summary({ by: 'ticker', groups: [group({ key: 'AAPL.US' })] }));
    await settle();
    const table = el.querySelector('table')!;
    expect(table.textContent).toContain('Ticker');
    expect(table.textContent).toContain('AAPL.US');
  });

  it('keeps the grouping in the address, so Back and a shared link return to it (REQ-UX-NAV-12)', async () => {
    await flushSummaries('strategy');
    Array.from(el.querySelectorAll<HTMLButtonElement>('[role=radio]'))
      .find((b) => b.textContent?.trim() === 'By ticker')!
      .click();
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/tca/summary');
    req.flush(summary({ by: 'ticker', groups: [group({ key: 'AAPL.US' })] }));
    await settle();
    expect(TestBed.inject(Router).url).toContain('costs_by=ticker');
  });

  it('counts the orders left out for want of a decision price', async () => {
    for (const r of await both()) {
      const by = byOf(r);
      r.flush(
        by === 'all'
          ? summary({ orders_without_decision: 2 })
          : summary({ by: 'strategy', groups: [group({ key: 'momentum-v3' })] }),
      );
    }
    await settle();
    expect(el.querySelector('.left-out')?.textContent).toContain(
      '2 orders have no decision price, so these figures leave them out.',
    );
  });

  it('says nothing about left-out orders when there are none', async () => {
    await flushSummaries('strategy');
    expect(el.querySelector('.left-out')).toBeNull();
  });

  it('shows a calm empty state before the first order', async () => {
    for (const r of await both()) {
      r.flush(summary({ groups: [] }));
    }
    await settle();
    // One empty state for the page: it names the journal too and links to orders.
    expect(el.textContent).toContain('Costs show here after the first filled order.');
    expect(el.querySelectorAll('app-empty-state').length).toBe(1);
    expect(el.querySelector('a[href="/strategies"]')?.textContent).toContain('Follow a strategy');
    expect(fixture.componentInstance.noTrades()).toBe(true);
    expect(el.querySelector('table')).toBeNull();
    // What shortfall means shows before the first trade too.
    expect(el.textContent).toContain('Shortfall is the gap between the price');
  });

  it('marks totals with a missing or old rate (REQ-BOOKS-ST-2, REQ-BOOKS-ST-3)', async () => {
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    for (const r of await both())
      r.flush(
        summary({
          by: byOf(r) as 'strategy',
          base_currency: 'EUR',
          fx_missing: ['CHF'],
          fx_stale_day: '2026-10-01',
        }),
      );
    await settle();
    expect(el.querySelector('app-left-out-note')?.textContent).toContain(
      'Orders in CHF have no exchange rate, so there is no total in EUR.',
    );
    expect(el.querySelector('app-stale-note')?.textContent).toContain('more than a week old');
  });
});
