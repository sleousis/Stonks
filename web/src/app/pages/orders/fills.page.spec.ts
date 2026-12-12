import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { FillView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { auditTable } from '../../shared/ui/data-table/table-audit';
import { nextRequest, tick } from '../../../testing/http';
import { TicksService } from '../../api/ticks.service';
import { FillsPage, runChoiceLabel } from './fills.page';
import { pageThrough } from './server-paging.testing';

function fill(i: number): FillView {
  return {
    mode: 'paper',
    live: false,
    id: i,
    order_client_id: `2026-09-25:momentum-v3:T${i}.US:buy`,
    ticker: `T${i}.US`,
    side: i % 2 ? 'sell' : 'buy',
    quantity: 10,
    price: 101.5,
    fee: 0.25,
    tick_id: 't1',
    filled_at: '2026-09-25T20:46:00Z',
  };
}

describe('FillsPage', () => {
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: TicksService,
          useValue: {
            list: vi.fn(async () => ({
              items: [
                {
                  id: 't1',
                  as_of: '2026-09-25',
                  started_at: '2026-09-25T20:45:00Z',
                  status: 'ok',
                  summary: { dry_run: false, broker_mode: 'paper' },
                },
              ],
            })),
          },
        },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  it('Next twice loads offset 50 then 100 and the range reads 101–150', async () => {
    const run = await pageThrough(FillsPage, '/api/orders/fills', 50, fill);
    expect(run.offsets).toEqual([0, 50, 100]);
    expect(run.range).toBe('101–150 of 250');
    expect(run.keptRowsWhileLoading).toEqual([true, true]);
  });

  it('filters by the tick in the URL and links to the order and the run, not raw ids', async () => {
    const fixture = TestBed.createComponent(FillsPage);
    fixture.componentRef.setInput('tick', 't1');
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/orders/fills');
    expect(req.request.urlWithParams).toContain('tick_id=t1');
    req.flush({ items: [fill(0)], total: 1, limit: 50, offset: 0 });
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    const el = fixture.nativeElement as HTMLElement;
    // The run is picked from the recent runs by day and mode, never typed as an id (F70).
    const run = el.querySelector<HTMLSelectElement>('select#ff-tick')!;
    expect([...run.options].map((o) => o.textContent?.trim())).toEqual([
      'Any run',
      runChoiceLabel({
        id: 't1',
        as_of: '2026-09-25',
        started_at: '2026-09-25T20:45:00Z',
        status: 'ok',
        summary: { dry_run: false, broker_mode: 'paper' },
      } as never),
    ]);
    expect(run.options[1].textContent).toContain('paper');
    expect(el.querySelector('#ff-order')).toBeNull();
    expect(el.textContent).not.toContain('client id');
    // The ticker opens the order; no column repeats "View order" or "View run".
    const orderLink = el.querySelector(`td a[href="/orders/${fill(0).order_client_id}"]`);
    expect(orderLink?.textContent?.trim()).toBe(fill(0).ticker);
    expect(orderLink?.getAttribute('aria-label')).toContain('Order details:');
    expect(el.textContent).not.toContain('View order');
    expect(el.textContent).not.toContain('View run');
    expect(auditTable(el)).toEqual([]);
    // The run it came from is one tap away, in the row detail.
    el.querySelector<HTMLButtonElement>('table button[aria-expanded]')!.click();
    fixture.detectChanges();
    expect(el.querySelector('a[href="/orders/ticks/t1"]')?.textContent?.trim()).toBe(
      'Open the trading run',
    );
    expect(el.textContent).not.toContain('2026-09-25:momentum-v3');
    const side = [...el.querySelectorAll('td')].find((td) => td.dataset['label'] === 'Side');
    expect(side?.querySelector('app-side-tag .tag')?.getAttribute('data-side')).toBe('buy');
    const price = [...el.querySelectorAll('td')].find((td) => td.dataset['label'] === 'Price');
    expect(price?.classList).toContain('num');
    // The fee shows on phone cards too, as before the redesign.
    const fee = [...el.querySelectorAll('td')].find((td) => td.dataset['label'] === 'Fee');
    expect(fee?.classList).not.toContain('hide-phone');
  });

  it('explains when fills appear, without jargon', async () => {
    const fixture = TestBed.createComponent(FillsPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/orders/fills')).flush({
      items: [],
      total: 0,
      limit: 50,
      offset: 0,
    });
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('real trading run');
    expect(text).not.toContain(';');
  });

  it('folds the filters behind a Filter button on phones, counting the ones set', async () => {
    const fixture = TestBed.createComponent(FillsPage);
    fixture.componentRef.setInput('tick', 't1');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/orders/fills')).flush({
      items: [],
      total: 0,
      limit: 50,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const toggle = el.querySelector<HTMLButtonElement>('button.filter-toggle')!;
    const form = el.querySelector('#fills-filters')!;
    expect(toggle.getAttribute('aria-controls')).toBe('fills-filters');
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(toggle.querySelector('.count-badge')?.textContent?.trim()).toBe('1');
    expect(form.classList).not.toContain('always');
    expect(form.classList).not.toContain('open');
    toggle.click();
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(form.classList).toContain('open');
  });
});
