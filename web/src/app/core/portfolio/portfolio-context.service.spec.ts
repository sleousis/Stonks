import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { OrdersService } from '../../api/orders.service';
import { PortfolioService } from '../../api/portfolio.service';
import { provideApi } from '../../api/provide-api';
import { nextRequest, page } from '../../../testing/http';
import { TRADER } from '../../../testing/auth-fixtures';
import { book } from '../../../testing/portfolio-fixtures';
import { SessionService } from '../auth/session.service';
import { bookState } from '../../shared/ui/no-book';
import { PortfolioContextService, liveIn } from './portfolio-context.service';

const LIST = [
  { id: 'pf_default', name: 'Main', mode: 'paper', is_default: true },
  { id: 'pf_b', name: 'Second', mode: 'live' },
];

describe('liveIn', () => {
  const options = [
    book({ id: 'pf_1', name: 'Main', trading: 'live', is_default: true }),
    book({ id: 'pf_2', name: 'Practice' }),
  ];

  it('says paper or real money for a listed portfolio, the default one without an id', () => {
    expect(liveIn(options, 'pf_1')).toBe(true);
    expect(liveIn(options, 'pf_2')).toBe(false);
    expect(liveIn(options, null)).toBe(true);
  });

  it('never says paper for a portfolio the list does not hold', () => {
    expect(liveIn(options, 'pf_someone_else')).toBeNull();
    expect(liveIn([], 'pf_1')).toBeNull();
    expect(liveIn([], null)).toBeNull();
  });
});

describe('PortfolioContextService', () => {
  let ctx: PortfolioContextService;
  let controller: HttpTestingController;

  beforeEach(() => {
    localStorage.removeItem('stonks.portfolio');
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    ctx = TestBed.inject(PortfolioContextService);
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function load(body: object | null = LIST, status = 200) {
    const loading = ctx.load();
    const req = await nextRequest(controller, '/api/portfolios');
    if (status === 200) req.flush(Array.isArray(body) ? page(body) : body);
    else req.flush({ title: 'x', status }, { status, statusText: 'x' });
    await loading;
  }

  it('lists portfolios and offers a choice when there is more than one', async () => {
    await load();
    expect(ctx.state()).toBe('ready');
    expect(ctx.hasChoice()).toBe(true);
    expect(ctx.current()?.id).toBe('pf_default');
    expect(ctx.query()).toEqual({});
  });

  it('names a portfolio, and never says the id of one it does not know', async () => {
    await load();
    expect(ctx.nameOf('pf_b')).toBe('Second');
    expect(ctx.nameOf('pf_someone_else')).toBe('Portfolio');
  });

  it('sends the picked portfolio and remembers it', async () => {
    await load();
    ctx.select('pf_b');
    expect(ctx.selectedId()).toBe('pf_b');
    expect(ctx.query()).toEqual({ portfolio_id: 'pf_b' });
    expect(localStorage.getItem('stonks.portfolio')).toBe('pf_b');
    ctx.select(null);
    expect(ctx.query()).toEqual({});
    expect(localStorage.getItem('stonks.portfolio')).toBeNull();
  });

  it('drops a remembered portfolio that is gone', async () => {
    localStorage.setItem('stonks.portfolio', 'pf_old');
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    ctx = TestBed.inject(PortfolioContextService);
    controller = TestBed.inject(HttpTestingController);
    expect(ctx.query()).toEqual({});
    await load();
    expect(ctx.selectedId()).toBeNull();
    expect(localStorage.getItem('stonks.portfolio')).toBeNull();
  });

  it('knows when the user has no portfolio (UX-13)', async () => {
    expect(ctx.noBook()).toBe(false);
    await load([]);
    expect(ctx.noBook()).toBe(true);
    expect(ctx.hasBook()).toBe(false);
  });

  it('counts a server without the list route as having a book', async () => {
    await load(null, 404);
    expect(ctx.hasBook()).toBe(true);
    expect(ctx.noBook()).toBe(false);
  });

  it('stays hidden on a server without the route', async () => {
    await load(null, 404);
    expect(ctx.state()).toBe('missing');
    expect(ctx.hasChoice()).toBe(false);
    expect(ctx.query()).toEqual({});
  });

  it('first list 500, second ok: live() becomes true (UX-15)', async () => {
    await load(null, 500);
    expect(ctx.state()).toBe('failed');
    expect(ctx.live()).toBe(false);
    await load([{ id: 'pf_live', name: 'Real', trading: 'live', is_default: true }]);
    expect(ctx.state()).toBe('ready');
    expect(ctx.live()).toBe(true);
  });

  it('retries a failed read on its own, after a wait (UX-15)', async () => {
    vi.useFakeTimers();
    try {
      void ctx.load();
      await vi.advanceTimersByTimeAsync(0);
      controller
        .expectOne((r) => r.url.startsWith('/api/portfolios'))
        .flush({ title: 'x', status: 500 }, { status: 500, statusText: 'x' });
      await vi.advanceTimersByTimeAsync(0);
      expect(ctx.state()).toBe('failed');
      controller.expectNone((r) => r.url.startsWith('/api/portfolios'));
      await vi.advanceTimersByTimeAsync(2000);
      controller
        .expectOne((r) => r.url.startsWith('/api/portfolios'))
        .flush(page([{ id: 'pf_live', name: 'Real', trading: 'live', is_default: true }]));
      await vi.advanceTimersByTimeAsync(0);
      expect(ctx.live()).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it('load(true) starts a new read while one is running (UX-15)', async () => {
    const first = ctx.load();
    const stale = await nextRequest(controller, '/api/portfolios');
    const second = ctx.load(true);
    const fresh = await nextRequest(controller, '/api/portfolios');
    fresh.flush(page([{ id: 'pf_new', name: 'New', is_default: true }]));
    await second;
    stale.flush(page(LIST));
    await first;
    expect(ctx.options().map((p) => p.id)).toEqual(['pf_new']);
  });

  it('shows real money at once after a stage change, then reads the list again', async () => {
    const paper = { id: 'pf_1', name: 'Main', trading: 'paper', live_stage: 'broker_paper' };
    await load([{ ...paper, is_default: true }]);
    expect(ctx.live()).toBe(false);
    const reading = ctx.stageMoved({
      portfolio_id: 'pf_1',
      stage: 'live_small',
      real_money: true,
    });
    // Before the list answers: the stage change itself said so.
    expect(ctx.live()).toBe(true);
    expect(ctx.current()).toMatchObject({ live: true, live_stage: 'live_small' });
    (await nextRequest(controller, '/api/portfolios')).flush(
      page([{ ...paper, is_default: true, trading: 'live', live: true, live_stage: 'live_small' }]),
    );
    await reading;
    expect(ctx.live()).toBe(true);
  });

  it('a re-read that fails keeps the list, so LIVE stays, and tries again', async () => {
    vi.useFakeTimers();
    try {
      const live = [{ id: 'pf_live', name: 'Real', trading: 'live', is_default: true }];
      const answer = async (body: object, status = 200) => {
        await vi.advanceTimersByTimeAsync(0);
        controller
          .expectOne((r) => r.url.startsWith('/api/portfolios'))
          .flush(body, { status, statusText: 'x' });
        await vi.advanceTimersByTimeAsync(0);
      };
      void ctx.load();
      await answer(page(live));
      void ctx.load(true);
      await answer({ title: 'x', status: 500 }, 500);
      expect(ctx.state()).toBe('ready');
      expect(ctx.live()).toBe(true);
      await vi.advanceTimersByTimeAsync(2000);
      await answer(page([...live, { id: 'pf_b', name: 'Second', trading: 'paper' }]));
      expect(ctx.options().length).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it('reads the list again when a server stamp disagrees with it', async () => {
    const paper = { id: 'pf_1', name: 'Main', trading: 'paper', is_default: true };
    await load([paper]);
    // The same answer, and a portfolio this person does not see: nothing to read.
    ctx.checkStamps([
      { portfolio_id: 'pf_1', live: false },
      { portfolio_id: 'pf_other', live: true },
    ]);
    await Promise.resolve();
    controller.expectNone((r) => r.url.startsWith('/api/portfolios'));
    // Moved to real money in another tab or from the shell.
    ctx.checkStamps([{ portfolio_id: 'pf_1', live: true }]);
    (await nextRequest(controller, '/api/portfolios')).flush(page([{ ...paper, trading: 'live' }]));
    await vi.waitFor(() => expect(ctx.live()).toBe(true));
  });

  it('a list that failed keeps its pages while it is asked again', async () => {
    vi.useFakeTimers();
    try {
      const answer = async (body: object, status = 200) => {
        controller
          .expectOne((r) => r.url.startsWith('/api/portfolios'))
          .flush(body, { status, statusText: 'x' });
        await vi.advanceTimersByTimeAsync(0);
      };
      void ctx.load();
      await vi.advanceTimersByTimeAsync(0);
      expect(bookState(ctx)).toBe('pending');
      await answer({ title: 'x', status: 500 }, 500);
      expect(bookState(ctx)).toBe('ready');
      // The retry: a half-written order must not go away with its page.
      await vi.advanceTimersByTimeAsync(2000);
      expect(ctx.state()).toBe('loading');
      expect(bookState(ctx)).toBe('ready');
      await answer(page(LIST));
      expect(bookState(ctx)).toBe('ready');
    } finally {
      vi.useRealTimers();
    }
  });

  it('the stored pick is per user (UX-07)', async () => {
    localStorage.setItem('stonks.portfolio.usr_1', 'pf_b');
    localStorage.setItem('stonks.portfolio.usr_admin', 'pf_default');
    const signIn = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    await signIn;
    await load();
    expect(ctx.selectedId()).toBe('pf_b');
    ctx.select(null);
    expect(localStorage.getItem('stonks.portfolio.usr_1')).toBeNull();
    expect(localStorage.getItem('stonks.portfolio.usr_admin')).toBe('pf_default');
    localStorage.removeItem('stonks.portfolio.usr_admin');
  });

  it('adds portfolio_id to portfolio, P&L, order and fill reads', async () => {
    await load();
    ctx.select('pf_b');
    const sent = async (path: string, body: object) => {
      const req = await nextRequest(controller, path);
      expect(req.request.urlWithParams, path).toContain('portfolio_id=pf_b');
      req.flush(body);
    };
    const page = { items: [], total: 0, offset: 0, limit: 50 };
    void TestBed.inject(PortfolioService).get();
    await sent('/api/portfolio', {});
    void TestBed.inject(PortfolioService).pnl();
    await sent('/api/pnl', { rows: [] });
    void TestBed.inject(OrdersService).list({ limit: 5 });
    await sent('/api/orders', page);
    void TestBed.inject(OrdersService).fills();
    await sent('/api/orders/fills', page);
  });
});
