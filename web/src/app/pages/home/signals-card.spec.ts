import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { FeedItemView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import type { TickRun } from '../../api/models';
import { formatWeekday } from '../../core/format/format';
import { NotificationFeedService } from '../../core/notify/notification-feed.service';
import { TradingDayService } from '../../core/schedule/trading-day.service';
import { WatchlistContextService } from '../../core/watchlists/watchlist-context.service';
import type { FillView } from '../../api/models';
import type { TicketView } from '../../api/tickets.service';
import {
  SignalsCard,
  fillNews,
  groupTickets,
  latestFills,
  nextTickDelay,
  priceCheckWords,
  ownRunCounts,
  quietRunsTitle,
  runDetail,
  runIsOwnRow,
  todaysRuns,
  todaysSignals,
} from './signals-card';

function run(overrides: Partial<TickRun>): TickRun {
  return {
    id: 't1',
    started_at: new Date(Date.now() - 60_000).toISOString(),
    finished_at: new Date().toISOString(),
    status: 'ok',
    summary: { orders_placed: 3, fills: 1, portfolio_id: 'pf_mine' },
    ...overrides,
  };
}

function item(overrides: Partial<FeedItemView>): FeedItemView {
  return {
    id: 1,
    category: 'signal',
    level: 'info',
    title: 'Buy AAPL.US',
    message: 'momentum-v3 entered AAPL.US',
    deep_link: '/strategies/momentum-v3',
    read_at: null,
    created_at: new Date().toISOString(),
    ...overrides,
  };
}

describe('todaysSignals', () => {
  const now = new Date('2026-09-26T12:00:00Z');

  it('keeps signals from the last 24 hours only', () => {
    const items = [
      item({ id: 1, created_at: '2026-09-26T11:00:00Z' }),
      item({ id: 2, created_at: '2026-09-25T21:00:00Z' }),
      item({ id: 3, created_at: '2026-09-25T11:00:00Z' }),
      item({ id: 4, category: 'order', created_at: '2026-09-26T11:00:00Z' }),
    ];
    expect(todaysSignals(items, now).map((i) => i.id)).toEqual([1, 2]);
  });
});

describe('trading runs on the blotter', () => {
  it("counts only the reader's own portfolios, never another book's orders (M15)", () => {
    // Someone else's run: the API sends no counts, so the line says only
    // "Trading run finished".
    const other = run({ summary: { orders_placed: null, fills: null } });
    expect(ownRunCounts(other)).toBeNull();
    expect(runDetail(other)).toBe('');
    // A many-book run: the API sums the reader's books only.
    const many = run({
      summary: {
        orders_placed: 3,
        fills: 2,
        portfolios: { pf_a: { orders_placed: 2, fills: 1 }, pf_b: { orders_placed: 1, fills: 1 } },
      } as TickRun['summary'],
    });
    expect(ownRunCounts(many)).toEqual({ orders: 3, fills: 2 });
    expect(runDetail(many)).toBe('3 orders, 2 fills in your portfolios.');
    const none = run({ summary: { portfolios: {} } as TickRun['summary'] });
    expect(ownRunCounts(none)).toBeNull();
  });

  it('ticks the countdown only as often as its text can change', () => {
    const now = Date.parse('2026-09-26T12:00:00Z');
    const at = (ms: number) => ({ next_run_at: new Date(now + ms).toISOString() });
    // Seconds show in the last hour, so the clock ticks every second there.
    expect(nextTickDelay(at(30 * 60_000), now)).toBe(1000);
    // Further out it waits for the next whole minute left.
    expect(nextTickDelay(at(2 * 3_600_000 + 25_000), now)).toBe(25_001);
    expect(nextTickDelay(at(2 * 86_400_000), now)).toBe(1);
    // No run yet: look again soon. A run that has passed: once a minute.
    expect(nextTickDelay(null, now)).toBe(1000);
    expect(nextTickDelay(at(-5000), now)).toBe(60_000);
  });

  it('keeps runs from the last 24 hours and says what they did', () => {
    const now = new Date('2026-09-26T12:00:00Z');
    const runs = [
      run({ id: 'a', started_at: '2026-09-26T11:00:00Z' }),
      run({ id: 'b', started_at: '2026-09-24T11:00:00Z' }),
    ];
    expect(todaysRuns(runs, now).map((r) => r.id)).toEqual(['a']);
    expect(runDetail(run({}))).toBe('3 orders, 1 fill in your portfolios.');
    expect(runDetail(run({ status: 'running' }))).toContain('now');
    // The plain reason, never the raw error (REQ-UX-TODAY-11).
    expect(runDetail(run({ status: 'error', summary: { error: 'KeyError: x' } }))).toBe(
      'Something went wrong inside Stonks.',
    );
  });
});

describe('quiet runs (FR-04)', () => {
  it('gives a run its own row only when it traded for you or did not finish cleanly', () => {
    expect(runIsOwnRow(run({}))).toBe(true);
    expect(runIsOwnRow(run({ summary: { orders_placed: null, fills: null } }))).toBe(false);
    // Your portfolios took part but nothing traded: still nothing for you.
    expect(runIsOwnRow(run({ summary: { orders_placed: 0, fills: 0 } }))).toBe(false);
    expect(runIsOwnRow(run({ summary: { orders_placed: 0, fills: 1 } }))).toBe(true);
    expect(runIsOwnRow(run({ status: 'error', summary: { error: 'Broker down' } }))).toBe(true);
    expect(quietRunsTitle(10)).toBe('10 trading runs finished, nothing for you');
    expect(quietRunsTitle(1)).toBe('1 trading run finished, nothing for you');
  });
});

describe('SignalsCard', () => {
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    // The strip reads the schedule. Here it has been read: nothing to wait for.
    TestBed.inject(TradingDayService)['settledSignal'].set(true);
  });

  afterEach(() => controller.verify());

  it('keeps the loading rows until the schedule is read, so nothing jumps', async () => {
    TestBed.inject(TradingDayService)['settledSignal'].set(false);
    const fixture = TestBed.createComponent(SignalsCard);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/notifications')).flush({ items: [], unread_count: 0 });
    (await nextRequest(controller, '/api/ticks')).flush({
      items: [],
      total: 0,
      limit: 10,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    TestBed.inject(TradingDayService)['settledSignal'].set(true);
    fixture.detectChanges();
    expect(el.querySelector('app-loading-state')).toBeNull();
  });

  it('lists today signals, marks new ones, and marks them read', async () => {
    const counter = TestBed.inject(NotificationFeedService);
    counter.set(5);
    const fixture = TestBed.createComponent(SignalsCard);
    fixture.detectChanges();
    const feed = await nextRequest(controller, '/api/notifications');
    expect(feed.request.urlWithParams).toContain('limit=100');
    feed.flush({
      items: [item({ id: 7 }), item({ id: 8, read_at: '2026-09-26T10:00:00Z', title: 'Sell X' })],
      unread_count: 1,
    });
    (await nextRequest(controller, '/api/ticks')).flush({
      items: [],
      total: 0,
      limit: 10,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelectorAll('li.row[data-kind="signal"]')).toHaveLength(2);
    expect(el.querySelectorAll('li.unread')).toHaveLength(1);
    // Now is marked on the tape (F21).
    expect(el.querySelector('li.row[data-kind="now"]')?.textContent).toContain('Now');
    expect(el.querySelector('a.title')?.getAttribute('href')).toBe('/strategies/momentum-v3');

    [...el.querySelectorAll('button')].find((b) => b.textContent?.includes('Mark all'))!.click();
    const read = await nextRequest(controller, '/api/notifications/read', 'POST');
    expect(read.request.body).toEqual({ ids: [7] });
    read.flush({ updated: 1, unread_count: 2 });
    (await nextRequest(controller, '/api/notifications')).flush({ items: [], unread_count: 2 });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('No signals today');
    // The bell takes the reply's count (UX-32).
    expect(counter.unread()).toBe(2);
  });

  it('keeps the signals of watched tickers when a watchlist is picked', async () => {
    const watch = TestBed.inject(WatchlistContextService);
    watch['listSignal'].set([
      {
        id: 'wl_1',
        name: 'Metals',
        tickers: ['GLD.US'],
        created_at: '2026-09-27T00:00:00Z',
        updated_at: '2026-09-27T00:00:00Z',
      },
    ]);
    watch['chosen'].set('wl_1');
    const fixture = TestBed.createComponent(SignalsCard);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/notifications')).flush({
      items: [
        item({ id: 1, title: 'ETF trend: sell some GLD.US' }),
        item({ id: 2, title: 'Momentum: buy MSFT.US' }),
      ],
      unread_count: 2,
    });
    (await nextRequest(controller, '/api/ticks')).flush({
      items: [],
      total: 0,
      limit: 10,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelectorAll('li.row[data-kind="signal"]')).toHaveLength(1);
    expect(el.textContent).toContain('sell some GLD.US');
    expect(el.textContent).not.toContain('MSFT.US');
  });

  it('counts down to the next trading run, not the earliest system job (UX-08)', async () => {
    const soon = (min: number) => new Date(Date.now() + min * 60_000).toISOString();
    TestBed.inject(TradingDayService)['jobsSignal'].set([
      {
        action: 'connections_sync',
        name: 'connections_sync',
        next_run_at: soon(5),
        next_as_of: null,
        trigger: 'interval',
      },
      {
        action: 'health',
        name: 'health',
        next_run_at: soon(10),
        next_as_of: null,
        trigger: 'interval',
      },
      // Half a minute short of 90, so a render in the same millisecond still reads 1h 29m.
      { action: 'tick', name: 'tick', next_run_at: soon(89.5), next_as_of: null, trigger: 'daily' },
    ]);
    const fixture = TestBed.createComponent(SignalsCard);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/notifications')).flush({ items: [], unread_count: 0 });
    (await nextRequest(controller, '/api/ticks')).flush({
      items: [],
      total: 0,
      limit: 10,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    const next = (fixture.nativeElement as HTMLElement).querySelector('.row.next')!;
    expect(next.querySelector('.title')?.textContent?.trim()).toBe('Next: Trading run');
    expect(next.textContent).toContain('1h 29m');
    expect(next.textContent).not.toMatch(/sync|Health|Tick/);
  });

  it('names the weekday of a trading run on another day', async () => {
    const at = new Date(Date.now() + 3 * 86_400_000).toISOString();
    TestBed.inject(TradingDayService)['jobsSignal'].set([
      { action: 'tick', name: 'tick', next_run_at: at, next_as_of: null, trigger: 'daily' },
    ]);
    const fixture = TestBed.createComponent(SignalsCard);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/notifications')).flush({ items: [], unread_count: 0 });
    (await nextRequest(controller, '/api/ticks')).flush({
      items: [],
      total: 0,
      limit: 10,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    const time = (fixture.nativeElement as HTMLElement).querySelector('.row.next .time')!;
    expect(time.querySelector('.weekday')?.textContent?.trim()).toBe(formatWeekday(at));
  });

  it('puts runs and signals on one tape in time order, then Now (F21)', async () => {
    const fixture = TestBed.createComponent(SignalsCard);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/notifications')).flush({
      items: [item({ id: 1, created_at: new Date(Date.now() - 3_600_000).toISOString() })],
      unread_count: 1,
    });
    (await nextRequest(controller, '/api/ticks')).flush({
      items: [run({ id: 'tk9' })],
      total: 1,
      limit: 10,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const rows = [...el.querySelectorAll('li.row')];
    expect(rows.map((r) => r.getAttribute('data-kind'))).toEqual(['signal', 'run', 'now']);
    expect(rows[1].querySelector('a.title')?.getAttribute('href')).toBe('/orders/ticks/tk9');
    // One word per state from the vocabulary: Done, not "succeeded" or "ok" (M5).
    expect(rows[1].querySelector('app-status-pill')?.textContent?.trim()).toBe('Done');
    expect(rows[1].textContent).toContain('3 orders, 1 fill in your portfolios.');
  });

  it('folds runs that did nothing for you into one line (FR-04)', async () => {
    const fixture = TestBed.createComponent(SignalsCard);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/notifications')).flush({ items: [], unread_count: 0 });
    const quiet = Array.from({ length: 9 }, (_, i) =>
      run({ id: `q${i}`, summary: { orders_placed: null, fills: null } }),
    );
    (await nextRequest(controller, '/api/ticks')).flush({
      items: [...quiet, run({ id: 'mine' })],
      total: 10,
      limit: 10,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const titles = [...el.querySelectorAll('li.row[data-kind="run"] .title')].map((t) =>
      t.textContent?.trim(),
    );
    expect(titles).toHaveLength(2);
    expect(titles).toContain('9 trading runs finished, nothing for you');
    expect(titles).toContain('Trading run finished');
  });

  it('says no run will fire while the scheduler is stopped (F5)', async () => {
    const day = TestBed.inject(TradingDayService);
    day['jobsSignal'].set([
      {
        action: 'tick',
        name: 'tick',
        next_run_at: new Date(Date.now() + 3_600_000).toISOString(),
        next_as_of: null,
        trigger: 'daily',
      },
    ]);
    day['loadedSignal'].set(true);
    day['runningSignal'].set(false);
    const fixture = TestBed.createComponent(SignalsCard);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/notifications')).flush({ items: [], unread_count: 0 });
    (await nextRequest(controller, '/api/ticks')).flush({
      items: [],
      total: 0,
      limit: 10,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    const next = (fixture.nativeElement as HTMLElement).querySelector('.row.next')!;
    expect(next.getAttribute('data-tone')).toBe('warn');
    expect(next.textContent).toContain('Scheduler stopped');
    expect(next.textContent).toContain('No trading run will fire');
    expect(next.textContent).not.toContain('Runs in');
  });

  it('shows the latest 8 signals and links to the rest (FR-23)', async () => {
    const fixture = TestBed.createComponent(SignalsCard);
    fixture.detectChanges();
    const items = Array.from({ length: 11 }, (_, i) =>
      item({ id: i + 1, created_at: new Date(Date.now() - i * 60_000).toISOString() }),
    );
    (await nextRequest(controller, '/api/notifications')).flush({ items, unread_count: 11 });
    (await nextRequest(controller, '/api/ticks')).flush({
      items: [],
      total: 0,
      limit: 10,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelectorAll('li.row[data-kind="signal"]')).toHaveLength(8);
    const more = el.querySelector<HTMLAnchorElement>('li.more a')!;
    expect(more.textContent?.trim()).toBe('See all 11 in Notifications');
    expect(more.getAttribute('href')).toBe('/notifications');
  });
});

describe('tape helpers', () => {
  const fill = (id: number, at: string, over: Partial<FillView> = {}): FillView => ({
    mode: 'paper',
    live: false,
    id,
    order_client_id: `o${id}`,
    tick_id: 't1',
    ticker: 'AAA.US',
    side: 'buy',
    quantity: 10,
    price: 20,
    fee: 0,
    filled_at: at,
    ...over,
  });

  it('keeps the latest session with fills, oldest first, and nothing older than a week', () => {
    const now = new Date('2026-09-28T09:00:00Z');
    const fills = [
      fill(1, '2026-09-25T20:46:00Z'),
      fill(2, '2026-09-25T20:45:00Z'),
      fill(3, '2026-09-24T20:45:00Z'),
    ];
    expect(latestFills(fills, now).map((f) => f.id)).toEqual([2, 1]);
    expect(latestFills([fill(4, '2026-09-10T20:45:00Z')], now)).toEqual([]);
  });

  it('says new fills once, never the ones there at load or after a portfolio switch (REQ-QUAL-A11Y-6)', () => {
    const at = '2026-09-25T20:45:00Z';
    const one = [fill(1, at)];
    const two = [fill(1, at), fill(2, at, { ticker: 'BBB.US' })];
    const read = (portfolio: string, fills: FillView[]) => ({
      portfolio,
      ids: new Set(fills.map((f) => String(f.id))),
    });
    expect(fillNews(null, read('pf_a', one), one)).toBeNull();
    expect(fillNews(read('pf_a', one), read('pf_a', one), one)).toBeNull();
    expect(fillNews(read('pf_a', one), read('pf_a', two), two)).toBe('New fill: BBB.US');
    const three = [...two, fill(3, at)];
    expect(fillNews(read('pf_a', one), read('pf_a', three), three)).toBe('2 new fills');
    expect(fillNews(read('pf_a', one), read('pf_b', two), two)).toBeNull();
    // A new fill the picked watchlist hides is not said.
    expect(fillNews(read('pf_a', one), read('pf_a', two), one)).toBeNull();
  });

  it('says a price check in words, with a tone (23.6)', () => {
    expect(priceCheckWords({ status: 'clean', held: [] })).toEqual({
      text: 'Prices agree with a second source.',
      tone: 'default',
    });
    expect(priceCheckWords({ status: 'gaps', held: ['A.US', 'B.US'] }).text).toBe(
      '2 tickers differ from a second source. New orders in them wait.',
    );
    expect(priceCheckWords({ status: 'systematic', held: [] }).tone).toBe('halt');
  });

  it('groups waiting tickets by portfolio and day, at the first one', () => {
    const t = (id: string, pf: string, created: string) =>
      ({
        id,
        portfolio_id: pf,
        portfolio_name: pf === 'p1' ? 'Main' : 'Other',
        as_of: '2026-09-25',
        created_at: created,
        status: 'awaiting_approval',
      }) as TicketView;
    const groups = groupTickets([
      t('a', 'p1', '2026-09-25T21:00:00Z'),
      t('b', 'p1', '2026-09-25T20:50:00Z'),
      t('c', 'p2', '2026-09-25T21:05:00Z'),
    ]);
    expect(groups.map((g) => [g.name, g.tickets.length, g.at])).toEqual([
      ['Main', 2, '2026-09-25T20:50:00Z'],
      ['Other', 1, '2026-09-25T21:05:00Z'],
    ]);
  });
});
