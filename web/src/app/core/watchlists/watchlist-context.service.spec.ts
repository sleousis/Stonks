import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import { nextRequest, page } from '../../../testing/http';
import { WatchlistContextService, signalTicker } from './watchlist-context.service';

const TECH = {
  id: 'wl_1',
  name: 'Tech',
  tickers: ['AAPL.US'],
  created_at: '2026-09-27T00:00:00Z',
  updated_at: '2026-09-27T00:00:00Z',
};

describe('WatchlistContextService', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    http.verify();
    localStorage.clear();
  });

  it('filters by the picked list and remembers the pick', async () => {
    const ctx = TestBed.inject(WatchlistContextService);
    const loading = ctx.load();
    (await nextRequest(http, '/api/watchlists')).flush(page([TECH]));
    await loading;
    expect(ctx.keeps('MSFT.US')).toBe(true);
    ctx.select('wl_1');
    expect(ctx.selected()?.name).toBe('Tech');
    expect(ctx.keeps('aapl.us')).toBe(true);
    expect(ctx.keeps('MSFT.US')).toBe(false);
    expect(localStorage.getItem('stonks.watchlist')).toBe('wl_1');
    ctx.select(null);
    expect(ctx.tickers()).toBeNull();
    expect(localStorage.getItem('stonks.watchlist')).toBeNull();
  });

  it('ignores a remembered list that is gone, and a failed read', async () => {
    localStorage.setItem('stonks.watchlist', 'wl_gone');
    const ctx = TestBed.inject(WatchlistContextService);
    const loading = ctx.load();
    (await nextRequest(http, '/api/watchlists')).flush(null, {
      status: 500,
      statusText: 'Server Error',
    });
    await loading;
    expect(ctx.state()).toBe('failed');
    expect(ctx.selected()).toBeNull();
    expect(ctx.keeps('ANY.US')).toBe(true);
  });

  it('Watch adds a ticker to the picked list, and a second tap takes it off (NAV-10)', async () => {
    const ctx = TestBed.inject(WatchlistContextService);
    const loading = ctx.load();
    (await nextRequest(http, '/api/watchlists')).flush(page([TECH]));
    await loading;
    expect(ctx.watching('msft.us')).toBe(false);

    const adding = ctx.toggleWatch('msft.us');
    (await nextRequest(http, '/api/watchlists')).flush(page([TECH]));
    const put = await nextRequest(http, '/api/watchlists/wl_1', 'PATCH');
    expect(put.request.body).toEqual({ tickers: ['AAPL.US', 'MSFT.US'] });
    put.flush({ ...TECH, tickers: ['AAPL.US', 'MSFT.US'] });
    expect(await adding).toEqual({ added: true, list: 'Tech' });
    expect(ctx.watching('MSFT.US')).toBe(true);

    const removing = ctx.toggleWatch('MSFT.US');
    (await nextRequest(http, '/api/watchlists')).flush(
      page([{ ...TECH, tickers: ['AAPL.US', 'MSFT.US'] }]),
    );
    const off = await nextRequest(http, '/api/watchlists/wl_1', 'PATCH');
    expect(off.request.body).toEqual({ tickers: ['AAPL.US'] });
    off.flush(TECH);
    expect(await removing).toEqual({ added: false, list: 'Tech' });
    expect(ctx.watching('MSFT.US')).toBe(false);
  });

  it('the first Watch tap starts a list when there is none', async () => {
    const ctx = TestBed.inject(WatchlistContextService);
    const adding = ctx.toggleWatch('AAPL.US');
    (await nextRequest(http, '/api/watchlists')).flush(page([]));
    const made = await nextRequest(http, '/api/watchlists', 'POST');
    expect(made.request.body).toEqual({ name: 'Watchlist', tickers: ['AAPL.US'] });
    made.flush({ ...TECH, id: 'wl_2', name: 'Watchlist' });
    expect(await adding).toEqual({ added: true, list: 'Watchlist' });
    expect(ctx.watching('AAPL.US')).toBe(true);
  });

  it('Watch never starts a second list when yours could not be read', async () => {
    const ctx = TestBed.inject(WatchlistContextService);
    const loading = ctx.load();
    const down = { status: 500, statusText: 'Server Error' };
    (await nextRequest(http, '/api/watchlists')).flush(null, down);
    await loading;

    // Still down: nothing is written, and the button can say so.
    const failing = expect(ctx.toggleWatch('MSFT.US')).rejects.toThrow();
    (await nextRequest(http, '/api/watchlists')).flush(null, down);
    await failing;

    // Back: the ticker goes on the list that was there all along.
    const adding = ctx.toggleWatch('MSFT.US');
    (await nextRequest(http, '/api/watchlists')).flush(page([TECH]));
    const put = await nextRequest(http, '/api/watchlists/wl_1', 'PATCH');
    expect(put.request.body).toEqual({ tickers: ['AAPL.US', 'MSFT.US'] });
    put.flush({ ...TECH, tickers: ['AAPL.US', 'MSFT.US'] });
    expect(await adding).toEqual({ added: true, list: 'Tech' });
  });

  it('Watch keeps what changed on another device since the lists were read', async () => {
    const ctx = TestBed.inject(WatchlistContextService);
    const loading = ctx.load();
    (await nextRequest(http, '/api/watchlists')).flush(page([TECH]));
    await loading;

    const adding = ctx.toggleWatch('MSFT.US');
    const elsewhere = { ...TECH, tickers: ['AAPL.US', 'NVDA.US'] };
    (await nextRequest(http, '/api/watchlists')).flush(page([elsewhere]));
    const put = await nextRequest(http, '/api/watchlists/wl_1', 'PATCH');
    expect(put.request.body).toEqual({ tickers: ['AAPL.US', 'NVDA.US', 'MSFT.US'] });
    put.flush({ ...TECH, tickers: ['AAPL.US', 'NVDA.US', 'MSFT.US'] });
    await adding;

    // Taken off elsewhere already: the tap has nothing left to write.
    const removing = ctx.toggleWatch('MSFT.US');
    (await nextRequest(http, '/api/watchlists')).flush(page([elsewhere]));
    expect(await removing).toEqual({ added: false, list: 'Tech' });
    expect(ctx.watching('MSFT.US')).toBe(false);
  });

  it('a Watch tap before the lists arrived never takes the ticker off', async () => {
    const ctx = TestBed.inject(WatchlistContextService);
    const adding = ctx.toggleWatch('AAPL.US'); // the button still said Watch
    (await nextRequest(http, '/api/watchlists')).flush(page([TECH]));
    expect(await adding).toEqual({ added: true, list: 'Tech' });
    expect(ctx.watching('AAPL.US')).toBe(true);
  });

  it('reads the ticker from a signal title', () => {
    expect(signalTicker('aapl.us: entry signal')).toBe('AAPL.US');
    expect(signalTicker('Trading run finished')).toBeNull();
  });

  it('reads the ticker at the end of a signal title after the strategy name', () => {
    expect(signalTicker('ETF trend: sell some GLD.US')).toBe('GLD.US');
    expect(signalTicker('Momentum: buy brk-b.us')).toBe('BRK-B.US');
    expect(signalTicker('Crypto trend: buy BTC-USD.CC.')).toBe('BTC-USD.CC');
    expect(signalTicker('Quiet day: nothing to do')).toBeNull();
  });
});
