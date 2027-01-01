import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { PnlSeries, PortfolioView, TodayMarketsView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { activeFormat, browserFormat, formatDate, formatLongDay } from '../../core/format/format';
import { TradingDayService } from '../../core/schedule/trading-day.service';
import { AUTO_REFRESH_MS } from '../../shared/auto-refresh';
import { ADMIN, TRADER, UNAUTHORIZED, problem } from '../../../testing/auth-fixtures';
import { serverSaysMoved } from '../../../testing/console-events';
import { nextRequest, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { exchange, markets, mover } from '../../../testing/today-markets-fixtures';
import { HomePage, pricesFreshness, sessionDayName, standfirst } from './home.page';

const PORTFOLIO: PortfolioView = {
  data_as_of: null,
  mode: 'paper',
  live: false,
  taken_at: '2026-09-25T21:00:00Z',
  tick_id: 't2',
  currency: 'USD',
  cash: 25_000,
  positions: [
    {
      ticker: 'AAPL.US',
      quantity: 100,
      price: 230.5,
      price_date: '2026-09-25',
      market_value: 23_050,
      weight: 0.3,
      unrealized_pnl_pct: 0.05,
    },
    {
      ticker: 'MSFT.US',
      quantity: 70,
      price: 410,
      price_date: '2026-09-25',
      market_value: 28_700,
      weight: 0.37,
      unrealized_pnl_pct: -0.02,
    },
  ],
  positions_value: 51_750,
  total_value: 76_750,
  snapshot_total_value: 76_500,
};

const PNL: PnlSeries = {
  strategy_id: null,
  rows: [
    {
      day: '2026-09-25',
      total_value: 76_750,
      daily_change: -1_250,
      daily_return: -0.016,
      cumulative_return: -0.016,
      drawdown: -0.016,
    },
  ],
};

describe('HomePage', () => {
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    TestBed.inject(TradingDayService)['settledSignal'].set(true);
  });

  afterEach(() => controller.verify());

  async function signIn(me: typeof TRADER | null) {
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    const req = await nextRequest(controller, '/api/auth/me');
    if (me) {
      req.flush(me);
    } else {
      req.flush({ ...problem(401, 'reads_open'), code: 'reads_open' }, UNAUTHORIZED);
    }
    await loading;
  }

  async function flushCommon(over: Partial<TodayMarketsView> = { held: 2 }) {
    (await nextRequest(controller, '/api/notifications')).flush({ items: [], unread_count: 0 });
    (await nextRequest(controller, '/api/subscriptions')).flush(page([]));
    (await nextRequest(controller, '/api/ticks')).flush(page([]));
    // What waits for the person (F1) and the second-source price check, both quiet.
    (await nextRequest(controller, '/api/tickets')).flush(page([]));
    (await nextRequest(controller, '/api/orders/drafts')).flush(page([]));
    (await nextRequest(controller, '/api/health/price-check')).flush(null);
    await flushMarkets(over);
  }

  /** The parts that load once the page is idle. */
  async function flushMarkets(over: Partial<TodayMarketsView> = { held: 2 }) {
    (await nextRequest(controller, '/api/today/markets')).flush(
      markets({
        exchanges: [
          exchange({ calendar: '24/7', always_open: true, opens_at: null, closes_at: null }),
        ],
        ...over,
      }),
    );
    (await nextRequest(controller, '/api/market/breadth')).flush(EMPTY_BREADTH);
  }

  /** Signed-in people also get their watchlists and the first-run guide. */
  async function flushPersonal() {
    // Questions about a retired strategy's positions (REQ-STRAT-XA-2), none here.
    (await nextRequest(controller, '/api/retirement-choices')).flush(page([]));
    (await nextRequest(controller, '/api/watchlists')).flush(page([]));
    (await nextRequest(controller, '/api/onboarding')).flush({
      steps: [],
      complete: true,
      dismissed: false,
      show: false,
    });
  }

  async function flushTape() {
    (await nextRequest(controller, '/api/orders/fills')).flush(page([]));
    (await nextRequest(controller, '/api/orders')).flush(page([]));
  }

  const EMPTY_BREADTH = {
    status: 'ready',
    universe: 'US common stocks with recent prices',
    age_seconds: 5,
    refreshing: false,
    error: null,
    running_seconds: null,
    expected_seconds: 3,
    breadth: {
      as_of: null,
      members: 0,
      advancers: 0,
      decliners: 0,
      unchanged: 0,
      advance_decline_ratio: null,
      above_50: { days: 50, count: 0, eligible: 0, pct: null },
      above_200: { days: 200, count: 0, eligible: 0, pct: null },
      new_highs: 0,
      new_lows: 0,
      high_low_window: 252,
      index: 'SPY.US',
      distribution_days: null,
      distribution_dates: [],
      distribution_window: 25,
      lines: [{ key: 'empty', text: 'No price data yet.', tone: 'neutral' }],
    },
  };

  function page<T>(items: T[]) {
    return { items, total: items.length, limit: 500, offset: 0 };
  }

  it('shows a trader their portfolio, signals and strategies', async () => {
    await signIn(TRADER);
    const fixture = TestBed.createComponent(HomePage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolios')).flush(
      page([book({ id: 'pf_1', name: 'Main' })]),
    );
    (await nextRequest(controller, '/api/portfolio')).flush(PORTFOLIO);
    (await nextRequest(controller, '/api/pnl')).flush(PNL);
    await flushCommon();
    await flushPersonal();
    await flushTape();
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;

    // The page is called Today, and so is its title (F110); the long date leads the standfirst.
    expect(el.querySelector('h1')?.textContent).toBe('Today');
    expect(el.querySelector('.standfirst')?.textContent).toContain(
      `${formatLongDay(new Date())}. On ${sessionDayName('2026-09-25')} your paper portfolio fell 1.60%.`,
    );
    // The day is one tape in time order, after the headline figure (F21, F38).
    const headings = [...el.querySelectorAll('h2')].map((h) => h.textContent?.trim());
    expect(headings).toEqual([
      'My portfolio',
      'What moved',
      "Today's tape",
      'Exchanges',
      'Indices',
      'Headlines',
      'Market breadth',
      'Holdings 2',
      'Strategies I follow',
    ]);
    // Nothing waits: no Waiting for you block.
    expect(el.querySelector('app-waiting-block section')).toBeNull();
    expect(el.textContent).toContain('$76,750.00');
    expect(el.textContent).toContain('-$1,250.00');
    // Biggest holding first.
    const tickers = [...el.querySelectorAll('.ticker')].map((t) => t.textContent);
    expect(tickers).toEqual(['MSFT.US', 'AAPL.US']);
    controller.expectNone('/api/portfolio/totals');
  });

  it('never calls real money paper while the portfolio list could not be read', async () => {
    await signIn(TRADER);
    const fixture = TestBed.createComponent(HomePage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolios')).flush(problem(503, 'state_busy'), {
      status: 503,
      statusText: 'Unavailable',
    });
    (await nextRequest(controller, '/api/portfolio')).flush({ ...PORTFOLIO, live: true });
    (await nextRequest(controller, '/api/pnl')).flush(PNL);
    await flushCommon();
    await flushPersonal();
    await flushTape();
    await tick();
    fixture.detectChanges();
    const said = fixture.nativeElement.querySelector('.standfirst')?.textContent;
    expect(said).toContain('your live portfolio fell 1.60%.');
    expect(said).not.toContain('paper');
  });

  it('shows admins their own portfolio first, with the totals across traders below (M3)', async () => {
    await signIn(ADMIN);
    const fixture = TestBed.createComponent(HomePage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolios')).flush(
      page([book({ id: 'pf_1', name: 'Main' })]),
    );
    (await nextRequest(controller, '/api/portfolio/totals')).flush({
      portfolios: 4,
      owners: 3,
      currency: 'EUR',
      paper: { portfolios: 3, cash: 1000, total_value: 250_000 },
    });
    (await nextRequest(controller, '/api/portfolio')).flush(PORTFOLIO);
    (await nextRequest(controller, '/api/pnl')).flush(PNL);
    await flushCommon();
    await flushPersonal();
    await flushTape();
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const headings = [...el.querySelectorAll('h2')].map((h) => h.textContent?.trim());
    expect(headings).toEqual([
      'My portfolio',
      'All traders',
      'What moved',
      "Today's tape",
      'Exchanges',
      'Indices',
      'Headlines',
      'Market breadth',
      'Holdings 2',
      'Strategies I follow',
    ]);
    expect(el.textContent).toContain('$76,750.00');
    expect(el.textContent).toContain('€250,000.00');
  });

  it('puts Waiting for you first, under the header, when orders wait (flow 1)', async () => {
    await signIn(TRADER);
    const fixture = TestBed.createComponent(HomePage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolios')).flush(
      page([book({ id: 'pf_1', name: 'Main' })]),
    );
    (await nextRequest(controller, '/api/portfolio')).flush(PORTFOLIO);
    (await nextRequest(controller, '/api/pnl')).flush(PNL);
    (await nextRequest(controller, '/api/notifications')).flush({ items: [], unread_count: 0 });
    (await nextRequest(controller, '/api/subscriptions')).flush(page([]));
    (await nextRequest(controller, '/api/ticks')).flush(
      page([
        {
          id: 'tick_2',
          started_at: '2026-09-25T20:15:00Z',
          finished_at: '2026-09-25T20:16:00Z',
          status: 'ok',
          summary: null,
        },
        {
          id: 'tick_1',
          started_at: '2026-09-24T20:15:00Z',
          finished_at: '2026-09-24T20:16:00Z',
          status: 'error',
          summary: null,
        },
      ]),
    );
    (await nextRequest(controller, '/api/tickets')).flush(
      page([
        {
          id: 'tk1',
          portfolio_id: 'pf_1',
          live: false,
          portfolio_name: 'Main',
          as_of: '2026-09-25',
          expires_at: '2026-09-28T13:00:00Z',
          created_at: '2026-09-25T20:16:00Z',
          side: 'buy',
          ticker: 'AAA.US',
          quantity: 5,
          notional: 100,
          status: 'awaiting_approval',
          reason: {},
          rules: [],
        },
      ]),
    );
    (await nextRequest(controller, '/api/orders/drafts')).flush(page([]));
    (await nextRequest(controller, '/api/health/price-check')).flush(null);
    await flushMarkets();
    await flushPersonal();
    await flushTape();
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const headings = [...el.querySelectorAll('h2')].map((h) => h.textContent?.trim());
    expect(headings[0]).toBe('Waiting for you 1');
    expect(headings[1]).toBe('My portfolio');
    // The newest run, its time and its word.
    expect(el.querySelector('.standfirst')?.textContent).toMatch(
      /Last trading run Fri \d\d:15: Done\./,
    );
  });

  it('asks an anonymous dev visitor to sign in', async () => {
    await signIn(null);
    const fixture = TestBed.createComponent(HomePage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolios')).flush(
      problem(401, 'not_authenticated'),
      UNAUTHORIZED,
    );
    (await nextRequest(controller, '/api/portfolio')).flush(
      problem(401, 'not_authenticated'),
      UNAUTHORIZED,
    );
    (await nextRequest(controller, '/api/pnl')).flush(PNL);
    await flushCommon();
    await flushTape();
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('h1')?.textContent).toBe('Today');
    expect(el.querySelector('.banner a')?.getAttribute('href')).toBe('/login');
  });

  describe('first use and failures (REQ-UX-TODAY-10, REQ-UX-TODAY-11, REQ-UX-PAGE-10)', () => {
    const VIEWER_ONLY = { ...TRADER, role: 'viewer', scopes: ['read'] } as typeof TRADER;

    async function firstVisit(me: typeof TRADER, prices: number | null, watched = 0) {
      await signIn(me);
      const fixture = TestBed.createComponent(HomePage);
      fixture.detectChanges();
      (await nextRequest(controller, '/api/portfolios')).flush(page([]));
      if (me.role === 'admin') {
        (await nextRequest(controller, '/api/portfolio/totals')).flush({
          portfolios: 0,
          owners: 0,
          currency: 'EUR',
        });
      }
      await flushCommon({ watched, movers: watched ? [mover({ held: false })] : [] });
      (await nextRequest(controller, '/api/retirement-choices')).flush(page([]));
      await tick(5);
      fixture.detectChanges();
      if (prices !== null) {
        (await nextRequest(controller, '/api/market/coverage')).flush({
          items: [],
          total: prices,
          limit: 1,
          offset: 0,
        });
      }
      controller
        .match((r) => /watchlists|onboarding/.test(r.url))
        .forEach((r) => r.flush(page([])));
      await tick(5);
      fixture.detectChanges();
      return fixture.nativeElement as HTMLElement;
    }

    it('shows a new trader one next step with one action, and no empty cards (BUG-3)', async () => {
      const el = await firstVisit(TRADER, null);
      const step = el.querySelector('app-first-use')!;
      expect(step.textContent).toContain('Follow a strategy and its signals show up here.');
      const actions = [...step.querySelectorAll('a, button')];
      expect(actions).toHaveLength(1);
      expect(actions[0].getAttribute('href')).toBe('/welcome');
      for (const card of [
        'app-portfolio-card',
        'app-signals-card',
        'app-strategies-card',
        'app-holdings-section',
        'app-setup-card',
        'app-breadth-card',
        'app-moves-section',
      ]) {
        expect(el.querySelector(card), card).toBeNull();
      }
      // The markets still say something to somebody with nothing of their own.
      expect([...el.querySelectorAll('h2')].map((h) => h.textContent?.trim()).slice(-3)).toEqual([
        'Exchanges',
        'Indices',
        'Headlines',
      ]);
      expect(el.querySelector('app-exchanges-section li')?.textContent).toContain('Never closes');
      expect(el.textContent).not.toContain('Could not load');
      expect(el.textContent).not.toMatch(/\b0\.00/);
      controller.expectNone('/api/portfolio');
      controller.expectNone('/api/pnl');
      controller.expectNone('/api/orders/fills');
    });

    it('REQ-UX-TODAY-12: shows what moved on a watchlist before there is a portfolio', async () => {
      const el = await firstVisit(TRADER, null, 1);
      expect(el.querySelector('app-first-use')).not.toBeNull();
      expect(el.querySelector('app-moves-section .move')?.textContent).toContain('AAPL.US');
    });

    it('sends an admin of an empty install to load prices first', async () => {
      const el = await firstVisit(ADMIN, 0);
      const step = el.querySelector('app-first-use')!;
      expect(step.textContent).toContain('There are no prices yet');
      expect(step.querySelector('a')?.getAttribute('href')).toBe('/data');
    });

    it('sends an admin with prices to follow a strategy', async () => {
      const el = await firstVisit(ADMIN, 1200);
      expect(el.querySelector('app-first-use a')?.getAttribute('href')).toBe('/welcome');
    });

    it('never offers a reader something they cannot do', async () => {
      const el = await firstVisit(VIEWER_ONLY, null);
      const step = el.querySelector('app-first-use')!;
      expect(step.textContent).not.toContain('Follow a strategy');
      expect(step.querySelector('a')?.getAttribute('href')).toBe('/strategies');
    });

    async function withRun(run: object, failTickets = false) {
      await signIn(TRADER);
      const fixture = TestBed.createComponent(HomePage);
      fixture.detectChanges();
      (await nextRequest(controller, '/api/portfolios')).flush(
        page([book({ id: 'pf_1', name: 'Main' })]),
      );
      (await nextRequest(controller, '/api/portfolio')).flush(PORTFOLIO);
      (await nextRequest(controller, '/api/pnl')).flush(PNL);
      (await nextRequest(controller, '/api/notifications')).flush({ items: [], unread_count: 0 });
      (await nextRequest(controller, '/api/subscriptions')).flush(page([]));
      (await nextRequest(controller, '/api/ticks')).flush(
        page([
          {
            id: 'tick_9',
            started_at: '2026-09-25T20:15:00Z',
            finished_at: '2026-09-25T20:16:00Z',
            summary: null,
            ...run,
          },
        ]),
      );
      const tickets = await nextRequest(controller, '/api/tickets');
      if (failTickets) {
        tickets.flush(problem(500, 'boom'), { status: 500, statusText: 'Server error' });
      } else {
        tickets.flush(page([]));
      }
      (await nextRequest(controller, '/api/orders/drafts')).flush(page([]));
      (await nextRequest(controller, '/api/health/price-check')).flush(null);
      await flushMarkets();
      await flushPersonal();
      await flushTape();
      await tick(5);
      fixture.detectChanges();
      return { fixture, el: fixture.nativeElement as HTMLElement };
    }

    it('names a failed last run, its plain reason and a link to it', async () => {
      const { el } = await withRun({
        status: 'error',
        summary: { error: "KeyError: 'AAA'", error_type: 'Interrupted' },
      });
      const line = el.querySelector('app-last-run-note')!;
      expect(line.textContent).toMatch(/Last trading run Fri \d\d:15: Failed\./);
      expect(line.textContent).toContain('Stonks stopped while it was working.');
      expect(line.querySelector('a')?.getAttribute('href')).toBe('/orders/ticks/tick_9');
      expect(el.textContent).not.toContain('KeyError');
      // Said once: not in the standfirst too.
      expect(el.querySelector('.standfirst')?.textContent).not.toContain('Last trading run');
    });

    it('says a partly done run left your portfolio alone', async () => {
      const { el } = await withRun({
        status: 'partial',
        summary: { portfolios: { pf_1: { status: 'ok' } } },
      });
      const line = el.querySelector('app-last-run-note')!;
      expect(line.textContent).toContain('Partly done.');
      expect(line.textContent).toContain('Your portfolio was not affected.');
    });

    it('keeps the portfolio when a refresh fails, and says it is from the last read', async () => {
      const { fixture, el } = await withRun({ status: 'ok' });
      expect(el.querySelector('app-refresh-note')).toBeNull();
      fixture.componentInstance['store'].portfolio.reload();
      fixture.detectChanges();
      (await nextRequest(controller, '/api/portfolio')).flush(problem(500, 'boom'), {
        status: 500,
        statusText: 'Server error',
      });
      await tick(5);
      fixture.detectChanges();
      expect(el.querySelector('app-portfolio-card app-error-state')).toBeNull();
      const note = el.querySelector('app-refresh-note')!;
      expect(note.textContent).toContain('Could not refresh. This is what loaded last.');

      note.querySelector('button')!.click();
      fixture.detectChanges();
      (await nextRequest(controller, '/api/portfolio')).flush(PORTFOLIO);
      await tick(5);
      fixture.detectChanges();
      expect(el.querySelector('app-refresh-note')).toBeNull();
    });

    it('names a read that failed instead of showing nothing waiting, and retries it', async () => {
      const { fixture, el } = await withRun({ status: 'ok' }, true);
      const note = el.querySelector('app-partial-note [role="status"]')!;
      expect(note.textContent).toMatch(/1 of \d did not load: Orders waiting for you\./);
      note.querySelector('button')!.click();
      fixture.detectChanges();
      (await nextRequest(controller, '/api/tickets')).flush(page([]));
      await tick(5);
      fixture.detectChanges();
      expect(el.textContent).not.toContain('did not load');
    });
  });

  describe('during the session (UX-12)', () => {
    const START = Date.parse('2026-09-28T14:00:00Z');

    beforeEach(() => {
      // Intervals and the clock are fake; setTimeout stays real for the HTTP helpers.
      vi.useFakeTimers({ now: START, toFake: ['setInterval', 'clearInterval', 'Date'] });
    });
    afterEach(() => vi.useRealTimers());

    /** Today with one portfolio, every first read answered. */
    async function openToday() {
      await signIn(TRADER);
      const fixture = TestBed.createComponent(HomePage);
      fixture.detectChanges();
      (await nextRequest(controller, '/api/portfolios')).flush(
        page([book({ id: 'pf_1', name: 'Main' })]),
      );
      (await nextRequest(controller, '/api/portfolio')).flush(PORTFOLIO);
      (await nextRequest(controller, '/api/pnl')).flush(PNL);
      await flushCommon();
      await flushPersonal();
      await flushTape();
      await tick();
      fixture.detectChanges();
      return fixture;
    }

    /** Every request made since the last flush, by path; all answered. */
    async function askedAgain(fixture: { detectChanges(): void }): Promise<string[]> {
      for (let i = 0; i < 5; i++) {
        await tick(2);
        fixture.detectChanges();
      }
      const reqs = controller.match(() => true);
      const paths = reqs.map((r) => r.request.url.split('?')[0]);
      for (const r of reqs) {
        const path = r.request.url.split('?')[0];
        if (path === '/api/portfolio') r.flush(PORTFOLIO);
        else if (path === '/api/pnl') r.flush(PNL);
        else if (path === '/api/notifications') r.flush({ items: [], unread_count: 0 });
        else if (path === '/api/health/price-check') r.flush(null);
        else if (path === '/api/today/markets') r.flush(markets());
        else r.flush(page([]));
      }
      await tick();
      return paths;
    }

    it('a follow changed elsewhere is read again at once, and nothing else (REQ-QUAL-LIFT-5)', async () => {
      const fixture = await openToday();
      expect(await askedAgain(fixture)).toEqual([]);
      serverSaysMoved('follows');
      expect(await askedAgain(fixture)).toEqual(['/api/subscriptions']);
    });

    it('after AUTO_REFRESH_MS the feed, fills and portfolio are requested again', async () => {
      const fixture = await openToday();
      expect(await askedAgain(fixture)).toEqual([]);

      vi.advanceTimersByTime(AUTO_REFRESH_MS);
      const paths = await askedAgain(fixture);
      for (const path of [
        '/api/notifications',
        '/api/orders/fills',
        '/api/portfolio',
        '/api/pnl',
        '/api/subscriptions',
      ]) {
        expect(paths).toContain(path);
      }
    });

    it('reloads when the next trading run starts, before the minute is up', async () => {
      const day = TestBed.inject(TradingDayService);
      day['settledSignal'].set(true);
      day['jobsSignal'].set([
        {
          action: 'connections_sync',
          name: 'connections_sync',
          next_run_at: new Date(START + 5_000).toISOString(),
          next_as_of: null,
          trigger: 'interval',
        },
        {
          action: 'tick',
          name: 'tick',
          next_run_at: new Date(START + 20_000).toISOString(),
          next_as_of: null,
          trigger: 'daily',
        },
      ]);
      const fixture = await openToday();
      const el: HTMLElement = fixture.nativeElement;
      expect(el.querySelector('.row.next .title')?.textContent).toContain('Next: Trading run');

      vi.advanceTimersByTime(10_000);
      expect(await askedAgain(fixture)).toEqual([]);

      // The day service counts the run once its time has passed (its own spec covers when).
      day['passed'].update((n) => n + 1);
      const paths = await askedAgain(fixture);
      expect(paths).toContain('/api/notifications');
      expect(paths).toContain('/api/orders/fills');
      expect(paths).toContain('/api/portfolio');
    });
  });
});

describe('standfirst', () => {
  const base = { mode: 'paper' as const, dayReturn: null, sessionDay: null, lastRun: null };

  it("states the holdings' price date in one sentence and warns when it is old (TODAY-8)", () => {
    // Tuesday 15 Dec 2026: Monday's price is fresh, Friday's is older than the last session.
    const now = new Date('2026-12-15T12:00:00Z');
    const fresh = pricesFreshness([{ price_date: '2026-12-14' }, { price_date: null }], now);
    expect(fresh).toEqual({ oldest: '2026-12-14', stale: 0 });
    expect(standfirst({ ...base, nextRun: null, prices: fresh })).toBe(
      `Your paper portfolio has not moved yet. Prices of your holdings are from ${formatDate('2026-12-14')}.`,
    );
    const old = pricesFreshness(
      [{ price_date: '2026-12-14' }, { price_date: '2026-12-11' }, { price_date: '2026-12-10' }],
      now,
    );
    expect(old).toEqual({ oldest: '2026-12-10', stale: 2 });
    expect(standfirst({ ...base, nextRun: null, prices: old })).toContain(
      `Warning: 2 holdings have prices older than the last session, the oldest from ${formatDate('2026-12-10')}.`,
    );
    expect(
      standfirst({ ...base, nextRun: null, prices: { oldest: '2026-12-10', stale: 1 } }),
    ).toContain('Warning: 1 holding has a price older than the last session');
    expect(pricesFreshness([], now)).toBeNull();
  });

  it('names the last session by its day, never "Friday" one day and "today" the next (flow 1)', () => {
    expect(
      standfirst({
        ...base,
        dayReturn: 0.0004,
        sessionDay: 'Friday 4 Dec',
        lastRun: { at: 'Fri 22:15', word: 'Done' },
        nextRun: 'Mon 22:15',
      }),
    ).toBe(
      'On Friday 4 Dec your paper portfolio rose 0.04%. Last trading run Fri 22:15: Done. Next trading run Mon 22:15.',
    );
    expect(standfirst({ ...base, mode: 'live', dayReturn: -0.01, nextRun: null })).toBe(
      'Your live portfolio fell 1.00% today.',
    );
    expect(standfirst({ ...base, dayReturn: 0, sessionDay: 'Friday 4 Dec', nextRun: null })).toBe(
      'On Friday 4 Dec your paper portfolio was flat.',
    );
  });

  it('says the next run does not start while the scheduler is stopped, for everyone (F5)', () => {
    expect(standfirst({ ...base, nextRun: 'Mon 22:45' })).toBe(
      'Your paper portfolio has not moved yet. Next trading run Mon 22:45.',
    );
    expect(standfirst({ ...base, nextRun: 'Mon 22:45', stopped: true })).toBe(
      'Your paper portfolio has not moved yet. Next trading run Mon 22:45 does not start until an admin restarts the scheduler.',
    );
    expect(standfirst({ ...base, mode: null, nextRun: null, stopped: true })).toBe(
      'What your strategies signalled, and what runs next. No trading run starts until an admin restarts the scheduler.',
    );
  });
});

describe('standfirst: a missed trading run (REQ-PORT-TICK-19)', () => {
  const base = { mode: 'paper' as const, dayReturn: null, sessionDay: null, lastRun: null };

  it('says the run due did not finish, with the reason, before the last run', () => {
    expect(
      standfirst({
        ...base,
        nextRun: null,
        missed: { at: 'Fri 22:15', reason: 'did not run' },
        lastRun: { at: 'Thu 22:15', word: 'Done' },
      }),
    ).toBe(
      'Your paper portfolio has not moved yet. The trading run due Fri 22:15 has not finished: it did not start. Last trading run Thu 22:15: Done.',
    );
    expect(
      standfirst({ ...base, nextRun: null, missed: { at: '22:15', reason: 'still running' } }),
    ).toContain('has not finished: it is still running.');
    expect(
      standfirst({ ...base, nextRun: null, missed: { at: '22:15', reason: 'odd' } }),
    ).toContain('has not finished: it did not finish.');
  });
});

describe('sessionDayName', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-GB', timeZone: 'UTC', dateStyle: 'iso' }));
  afterEach(() => activeFormat.set(browserFormat()));

  it('is null for today and the weekday with its date for any other day', () => {
    const now = new Date('2026-12-06T09:00:00Z');
    expect(sessionDayName('2026-12-06', now)).toBeNull();
    expect(sessionDayName('2026-12-04', now)).toBe('Friday 4 Dec');
    expect(sessionDayName(null, now)).toBeNull();
  });
});
