import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import type { Type } from '@angular/core';
import { Router, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { JournalCalendar } from './journal-calendar';
import { JournalPlaybooks } from './journal-playbooks';
import { JournalResults } from './journal-results';
import { JournalTrades } from './journal-trades';
import { auditTable } from '../../shared/ui/data-table/table-audit';
import { bucket, calendar, group, leg } from './journal.fixtures';

async function settle(fixture: ComponentFixture<unknown>): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await tick(5);
    fixture.detectChanges();
  }
}

function setup<T>(component: Type<T>) {
  TestBed.configureTestingModule({
    imports: [component],
    providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
  });
  const controller = TestBed.inject(HttpTestingController);
  const fixture = TestBed.createComponent(component);
  fixture.detectChanges();
  return { controller, fixture, el: fixture.nativeElement as HTMLElement };
}

/** The trades tab also asks for reviews whose trade is gone. */
async function flushOrphans(controller: HttpTestingController, items: unknown[] = []) {
  (await nextRequest(controller, '/api/journal/orphaned-reviews')).flush({
    items,
    total: items.length,
    limit: 500,
    offset: 0,
  });
}

describe('JournalTrades', () => {
  it('lists trades with R, each linking to its review', async () => {
    const { controller, fixture, el } = setup(JournalTrades);
    const req = await nextRequest(controller, '/api/journal/trades');
    expect(req.request.urlWithParams).toContain('status=all');
    req.flush({ items: [leg()], total: 1, limit: 25, offset: 0 });
    await settle(fixture);
    const link = el.querySelector<HTMLAnchorElement>('table a')!;
    expect(link.getAttribute('href')).toBe('/journal/trades/7');
    const row = el.querySelector('tbody tr')!.textContent ?? '';
    expect(row).toContain('+2.0R');
    expect(row).toContain('By hand');
    expect(row).toContain('3 days');
    // Excursions and exit efficiency live on the trade review page.
    const heads = [...el.querySelectorAll('thead th')].map((h) => h.textContent?.trim() ?? '');
    expect(heads.some((h) => h.includes('Worst move'))).toBe(false);
    expect(heads.some((h) => h.includes('Exit efficiency'))).toBe(false);
    expect(el.textContent).not.toContain('Excursions');
    await flushOrphans(controller);
    controller.verify();
  });

  it('asks for open trades when the filter changes', async () => {
    const { controller, fixture, el } = setup(JournalTrades);
    (await nextRequest(controller, '/api/journal/trades')).flush({
      items: [],
      total: 0,
      limit: 25,
      offset: 0,
    });
    await settle(fixture);
    expect(el.textContent).toContain('No trades yet');
    const open = Array.from(el.querySelectorAll<HTMLButtonElement>('[role=radio]')).find(
      (b) => b.textContent?.trim() === 'Open',
    )!;
    open.click();
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/journal/trades');
    expect(req.request.urlWithParams).toContain('status=open');
    req.flush({
      items: [leg({ is_open: true, r_multiple: null, exit_trigger: null })],
      total: 1,
      limit: 25,
      offset: 0,
    });
    await settle(fixture);
    // Open trades have no R or exit yet: those columns go.
    const heads = [...el.querySelectorAll('thead th')].map((h) => h.textContent?.trim() ?? '');
    expect(heads.some((h) => h === 'R' || h.startsWith('R '))).toBe(false);
    expect(heads.some((h) => h.startsWith('Exit'))).toBe(false);
    await flushOrphans(controller);
    controller.verify();
  });
});

describe('JournalTrades from outside Stonks', () => {
  it('says where a synced or imported trade came from', async () => {
    const { controller, fixture, el } = setup(JournalTrades);
    (await nextRequest(controller, '/api/journal/trades')).flush({
      items: [leg({ source: 'import', trade_id: 1_000_000_000_003, leg_id: '1000000000003.1' })],
      total: 1,
      limit: 25,
      offset: 0,
    });
    await flushOrphans(controller);
    await settle(fixture);
    const row = el.querySelector('tbody tr')!.textContent ?? '';
    expect(row).toContain('By hand, Imported from a statement');
    controller.verify();
  });

  it('lists reviews whose trade is gone, with the ticker and dates', async () => {
    const { controller, fixture, el } = setup(JournalTrades);
    (await nextRequest(controller, '/api/journal/trades')).flush({
      items: [],
      total: 0,
      limit: 25,
      offset: 0,
    });
    await flushOrphans(controller, [
      {
        trade_id: 1_000_000_000_001,
        ticker: 'UP.US',
        entry_at: '2026-03-02T00:00:00Z',
        exit_at: null,
        tags: ['breakout'],
        mistakes: [],
        playbook_id: null,
        playbook_name: null,
        followed_plan: false,
        review: 'sold too early',
        updated_by: 'user:usr_a',
        updated_at: '2026-03-12T10:00:00+00:00',
      },
    ]);
    await settle(fixture);
    const section = el.querySelector('[aria-labelledby="orphans-title"]')!;
    expect(section.textContent).toContain('Reviews of trades that are gone');
    expect(section.textContent).toContain('UP.US');
    expect(section.textContent).toContain('sold too early');
    expect(section.textContent).toContain('Broke the plan, breakout');
    expect(section.textContent).toContain('Entered');
    controller.verify();
  });

  it('shows nothing extra when no review is orphaned', async () => {
    const { controller, fixture, el } = setup(JournalTrades);
    (await nextRequest(controller, '/api/journal/trades')).flush({
      items: [leg()],
      total: 1,
      limit: 25,
      offset: 0,
    });
    await flushOrphans(controller);
    await settle(fixture);
    expect(el.querySelector('[aria-labelledby="orphans-title"]')).toBeNull();
    controller.verify();
  });
});

describe('JournalTrades sorting', () => {
  it('sorts P&L on the server, so the order holds across pages', async () => {
    const { controller, fixture, el } = setup(JournalTrades);
    (await nextRequest(controller, '/api/journal/trades')).flush({
      items: [leg(), leg({ leg_id: '8.1', trade_id: 8, pnl: -5 })],
      total: 60,
      limit: 25,
      offset: 0,
    });
    await settle(fixture);
    const pnl = [...el.querySelectorAll<HTMLButtonElement>('thead th button')].find((b) =>
      b.textContent?.includes('P&L'),
    )!;
    pnl.click();
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/journal/trades');
    expect(req.request.urlWithParams).toContain('sort=pnl');
    expect(req.request.urlWithParams).toContain('dir=desc');
    req.flush({ items: [leg()], total: 60, limit: 25, offset: 0 });
    await settle(fixture);
    // plan and tags are review notes: one tap away, not a column of dashes
    const heads = [...el.querySelectorAll('thead th')].map((h) => h.textContent?.trim() ?? '');
    expect(heads.some((h) => h.startsWith('Plan') || h.startsWith('Tags'))).toBe(false);
    expect(auditTable(el)).toEqual([]);
    await flushOrphans(controller);
    controller.verify();
  });
});

/** The day note under the calendar loads today's note: none yet. */
function flushDayNote(controller: HttpTestingController): void {
  controller
    .match((r) => r.url.split('?')[0].endsWith('/api/journal/days'))
    .forEach((r) => r.flush([]));
}

describe('JournalCalendar', () => {
  it('draws the month with day and week totals', async () => {
    const { controller, fixture, el } = setup(JournalCalendar);
    (fixture.componentInstance as JournalCalendar).month.set('2026-03');
    (await nextRequest(controller, '/api/journal/calendar')).flush(calendar());
    await settle(fixture);
    const table = el.querySelector('table.cal')!;
    expect(table.querySelectorAll('tbody tr').length).toBe(6);
    expect(table.textContent).toContain('+$100.00');
    // Phones read a short figure that fits the day square.
    expect(table.querySelector('td.traded .amt-short')?.textContent?.trim()).toBe('+100');
    expect(el.textContent).toContain('By month');
    expect(el.querySelector('caption')?.textContent).toContain('March 2026');
    expect(el.textContent).toContain('1 trade closed');
    expect(el.textContent).not.toContain('1 trades');
    // The day note sits under the calendar (REQ-BOOKS-JRN-17), its form for those who may write.
    expect(el.querySelector('app-journal-day-note-view')).not.toBeNull();
    flushDayNote(controller);
    controller.verify();
  });

  it('takes the best and worst day from the month shown', async () => {
    const { controller, fixture, el } = setup(JournalCalendar);
    (fixture.componentInstance as JournalCalendar).month.set('2026-04');
    (await nextRequest(controller, '/api/journal/calendar')).flush(
      calendar({
        days: [bucket('2026-03-05', 100), bucket('2026-04-02', 30), bucket('2026-04-09', -20)],
        months: [bucket('2026-03', 100), bucket('2026-04', 10, 2)],
        trades: 3,
      }),
    );
    await settle(fixture);
    const tiles = el.querySelector('.tiles')!.textContent ?? '';
    expect(tiles).toContain('+$30.00');
    expect(tiles).toContain('-$20.00');
    expect(tiles).not.toContain('2026-03-05');
    flushDayNote(controller);
    controller.verify();
  });

  it('says so before the first closed trade', async () => {
    const { controller, fixture, el } = setup(JournalCalendar);
    (await nextRequest(controller, '/api/journal/calendar')).flush(
      calendar({ days: [], weeks: [], months: [], total: 0, trades: 0 }),
    );
    await settle(fixture);
    expect(el.textContent).toContain('No closed trades yet');
    expect(el.querySelector('app-first-trade a[href="/strategies"]')).not.toBeNull();
    expect(el.querySelector('table')).toBeNull();
    flushDayNote(controller);
    controller.verify();
  });
});

describe('the first trade on every tab (REQ-BOOKS-JRN-27)', () => {
  it('names the next step on Playbooks when nothing has traded', async () => {
    const { controller, fixture, el } = setup(JournalPlaybooks);
    const list = { items: [], total: 0, limit: 500, offset: 0 };
    (await nextRequest(controller, '/api/journal/playbooks')).flush(list);
    const probe = await nextRequest(controller, '/api/journal/trades');
    expect(probe.request.urlWithParams).toContain('limit=1');
    probe.flush(list);
    await settle(fixture);
    expect(el.textContent).toContain('No playbooks yet');
    expect(el.querySelector('app-first-trade a[href="/strategies"]')).not.toBeNull();
    controller.verify();
  });

  it('says the filters hide the trades, not that there are none', async () => {
    TestBed.configureTestingModule({
      imports: [JournalCalendar],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    await TestBed.inject(Router).navigateByUrl('/?tag=earnings');
    const controller = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(JournalCalendar);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/journal/calendar')).flush(
      calendar({ days: [], weeks: [], months: [], total: 0, trades: 0 }),
    );
    await settle(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('No trades match these filters');
    expect(el.querySelector('app-first-trade')).toBeNull();
  });
});

describe('JournalResults', () => {
  it('groups by plan first and names groups in plain words', async () => {
    const { controller, fixture, el } = setup(JournalResults);
    const req = await nextRequest(controller, '/api/journal/breakdown');
    expect(req.request.urlWithParams).toContain('by=plan');
    req.flush({
      portfolio_id: 'pf_default',
      by: 'plan',
      base_currency: 'USD',
      since: null,
      until: null,
      groups: [group({ profit_factor: 2.8466 })],
      unconverted: 0,
      fx_missing: [],
      fx_first_day: '2026-03-02',
      fx_last_day: '2026-03-31',
    });
    await settle(fixture);
    // the days of the rates behind the base amounts (REQ-BOOKS-X-12)
    expect(el.textContent).toContain('Exchange rates from');
    const text = el.querySelector('table')?.textContent ?? '';
    expect(text).toContain('Broke the plan');
    expect(text).toContain('+1.5R');
    expect(text).toContain('50.0%');
    expect(text).toContain('2.85');
    expect(text).not.toContain('2.8466');
    const heads = [...el.querySelectorAll('thead th')].map((h) => h.textContent?.trim() ?? '');
    expect(heads.some((h) => h.startsWith('Open'))).toBe(false);
    // expectancy and the largest win and loss (REQ-BOOKS-JRN-18)
    expect(heads.some((h) => h.startsWith('Per trade'))).toBe(true);
    expect(text).toContain('+$10.00');
    // the largest win and loss sit in the row detail
    expect(text).toContain('Details');
    controller.verify();
  });

  it('groups by another label from the filter pills', async () => {
    const { controller, fixture, el } = setup(JournalResults);
    (await nextRequest(controller, '/api/journal/breakdown')).flush({
      portfolio_id: 'pf_default',
      by: 'plan',
      base_currency: 'USD',
      since: null,
      until: null,
      groups: [],
      unconverted: 0,
      fx_missing: [],
    });
    await settle(fixture);
    const pills = [...el.querySelectorAll<HTMLButtonElement>('.filter-pill')];
    expect(pills.find((p) => p.getAttribute('aria-pressed') === 'true')?.textContent).toContain(
      'Plan',
    );
    pills.find((p) => p.textContent!.trim() === 'Tag')!.click();
    await settle(fixture);
    const req = await nextRequest(controller, '/api/journal/breakdown');
    expect(req.request.urlWithParams).toContain('by=tag');
    req.flush({
      portfolio_id: 'pf_default',
      by: 'tag',
      base_currency: 'USD',
      since: null,
      until: null,
      groups: [],
      unconverted: 0,
      fx_missing: [],
    });
    controller.verify();
  });
});

describe('JournalTrades filters (REQ-BOOKS-JRN-21)', () => {
  it('asks for the side and result picked and keeps them in the URL', async () => {
    const { controller, fixture, el } = setup(JournalTrades);
    (await nextRequest(controller, '/api/journal/trades')).flush({
      items: [leg()],
      total: 1,
      limit: 25,
      offset: 0,
    });
    await flushOrphans(controller);
    await settle(fixture);
    const [side, result] = [...el.querySelectorAll<HTMLSelectElement>('.journal-filters select')];
    side.value = 'short';
    side.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const first = await nextRequest(controller, '/api/journal/trades');
    expect(first.request.urlWithParams).toContain('side=short');
    first.flush({ items: [], total: 0, limit: 25, offset: 0 });
    await settle(fixture);
    expect(el.textContent).toContain('No trades match these filters');
    result.value = 'loss';
    result.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const second = await nextRequest(controller, '/api/journal/trades');
    expect(second.request.urlWithParams).toContain('side=short');
    expect(second.request.urlWithParams).toContain('outcome=loss');
    second.flush({ items: [], total: 0, limit: 25, offset: 0 });
    await settle(fixture);
    const url = TestBed.inject(Router).url;
    expect(url).toContain('side=short');
    expect(url).toContain('outcome=loss');
    controller.verify();
  });

  it('reads the filters from a shared link', async () => {
    TestBed.configureTestingModule({
      imports: [JournalTrades],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    await TestBed.inject(Router).navigateByUrl('/?tag=earnings&plan=broke&status=closed');
    const controller = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(JournalTrades);
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/journal/trades');
    expect(req.request.urlWithParams).toContain('tag=earnings');
    expect(req.request.urlWithParams).toContain('plan=broke');
    expect(req.request.urlWithParams).toContain('status=closed');
    req.flush({ items: [], total: 0, limit: 25, offset: 0 });
    await flushOrphans(controller);
    await settle(fixture);
    // "More filters" says two of its filters are on
    expect(
      (fixture.nativeElement as HTMLElement).querySelector('.more-filters .count')?.textContent,
    ).toContain('2');
    controller.verify();
  });
});
