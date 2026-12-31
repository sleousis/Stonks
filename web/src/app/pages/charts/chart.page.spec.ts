import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { ChartView, CompareView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { JobsService } from '../../core/jobs/jobs.service';
import { formatDate } from '../../core/format/format';
import { TRADER } from '../../../testing/auth-fixtures';
import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import { trigger } from '../../../testing/alert-trigger-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import { setTickers, tickerChips } from '../../../testing/ticker-field';
import { book } from '../../../testing/portfolio-fixtures';
import { showLatestPrices } from '../../../testing/live-prices';
import { auditTable } from '../../shared/ui/data-table/table-audit';
import { ChartPage } from './chart.page';

function view(days: number): ChartView {
  const bars = Array.from({ length: days }, (_, i) => {
    const d = new Date(Date.UTC(2025, 0, 1 + i)).toISOString().slice(0, 10);
    const close = 100 + i;
    return {
      timestamp: `${d}T00:00:00`,
      open: close - 0.5,
      high: close + 1,
      low: close - 1,
      close,
      adj_close: close,
      volume: 1_000,
    };
  });
  const last = bars.at(-1)?.timestamp.slice(0, 10) ?? '2025-01-01';
  return {
    data_as_of: null,
    ticker: 'UP.US',
    interval: '1d',
    truncated: false,
    portfolio_id: 'pf_1',
    bars,
    fills: [
      {
        filled_at: `${last}T20:00:00Z`,
        side: 'buy',
        quantity: 10,
        price: 120,
        ticker: 'UP.US',
        order_client_id: 'o1',
        strategy_id: 'momentum_3fa9c21b',
      },
    ],
    signals: [
      {
        as_of: last,
        strategy_id: 'starter_trend',
        strategy_name: 'Simple trend',
        kind: 'entry',
        strength: 0.5,
        reason: 'trend is up',
        target_weight: 0.125,
      },
    ],
  };
}

function comparison(tickers: string[], days = 40, window = 63): CompareView {
  const start = '2025-01-01';
  return {
    data_as_of: null,
    start,
    end: '2025-02-09',
    window,
    missing: [],
    series: tickers.map((ticker, k) => {
      const points = Array.from({ length: days }, (_, i) => ({
        time: new Date(Date.UTC(2025, 0, 1 + i)).toISOString().slice(0, 10),
        value: 100 + (k === 0 ? i : -i / 2),
      }));
      return {
        ticker,
        points,
        drawdown: points.map((pt) => ({ time: pt.time, value: k === 0 ? 0 : pt.value / 100 - 1 })),
        rolling_sharpe: points.map((pt) => ({ time: pt.time, value: k === 0 ? 1.5 : -0.5 })),
        total_return: points.at(-1)!.value / 100 - 1,
        max_drawdown: k === 0 ? 0 : points.at(-1)!.value / 100 - 1,
        sharpe: k === 0 ? 1.5 : -0.5,
        periods_per_year: 252,
      };
    }),
  };
}

function param(url: string, name: string): string | null {
  return new URL(url, 'http://test').searchParams.get(name);
}

function limitOf(url: string): string | null {
  return new URL(url, 'http://test').searchParams.get('limit');
}

describe('ChartPage', () => {
  let http: HttpTestingController;
  let engine: FakeChartEngine;

  beforeEach(async () => {
    engine = new FakeChartEngine();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        provideFakeChart(engine),
      ],
    });
    http = TestBed.inject(HttpTestingController);
    // Live prices are asked for 300 ms later, which a slow run would see.
    showLatestPrices();
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await loading;
  });

  // The instrument facts, the forecast fan and the live price load on their
  // own, the last after a timer; they have their own specs.
  afterEach(() => {
    http.match(
      (r) =>
        r.url.startsWith('/api/market/instruments/') ||
        r.url.split('?')[0].endsWith('/forecast') ||
        r.url === '/api/charts/forecast-models' ||
        r.url.startsWith('/api/live-prices'),
    );
    http.verify();
  });

  async function render(
    ticker?: string,
    books = [book({ id: 'pf_1', name: 'Main' })],
    vs?: string,
  ) {
    const fixture = TestBed.createComponent(ChartPage);
    if (ticker) fixture.componentRef.setInput('ticker', ticker);
    if (vs) fixture.componentRef.setInput('vs', vs);
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios')).flush(page(books));
    (await nextRequest(http, '/api/watchlists')).flush(page([]));
    return fixture;
  }

  it('draws candles, averages, your fills and signals for the ticker', async () => {
    const fixture = await render('up.us');
    const req = await nextRequest(http, '/api/charts/UP.US');
    expect(limitOf(req.request.urlWithParams)).toBe(String(369 + 199));
    req.flush(view(400));
    const cmp = await nextRequest(http, '/api/charts/compare');
    expect(param(cmp.request.urlWithParams, 'tickers')).toBe('UP.US');
    expect(param(cmp.request.urlWithParams, 'limit')).toBe(String(369 + 199));
    // The very days the candles show: a year back from 4 February 2026 (U-23).
    expect(param(cmp.request.urlWithParams, 'start')).toBe('2025-02-04');
    expect(param(cmp.request.urlWithParams, 'end')).toBe('2026-02-04');
    cmp.flush(comparison(['UP.US']));
    await tick(5);
    fixture.detectChanges();
    await tick(5);
    fixture.detectChanges();

    const drawn = engine.lastPrice!;
    expect(drawn.candles.length).toBe(366);
    expect(drawn.overlays.map((o) => o.id)).toEqual(['ma50', 'ma200']);
    expect(drawn.markers).toEqual([
      { time: drawn.candles.at(-1)!.time, kind: 'buy', text: 'B' },
      { time: drawn.candles.at(-1)!.time, kind: 'entry', text: '' },
    ]);
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('h1')?.textContent).toContain('UP.US');
    // The last close as the headline figure, and a standfirst from the data.
    expect(el.querySelector('.quote .price')?.textContent?.trim()).toMatch(/^[\d,]+\.\d{2}$/);
    // F120: the range and the last close date, not the move the figure shows.
    expect(el.querySelector('.standfirst')?.textContent).toMatch(
      /^Daily candles over 1Y, last close /,
    );
    // F66: on phones the drawing toggles fold behind Layers, which counts what is drawn.
    const layers = el.querySelector<HTMLButtonElement>('.layers-toggle')!;
    expect(layers.getAttribute('aria-expanded')).toBe('false');
    expect(layers.textContent).toContain('5 on');
    layers.click();
    fixture.detectChanges();
    expect(el.querySelector('#chart-layers')?.classList).toContain('open');
    // The signal's target weight is a figure; its reason waits behind Details.
    const signalTable = [...el.querySelectorAll('app-data-table')].at(-1)!;
    expect(signalTable.textContent).toContain('12.50%');
    expect(signalTable.querySelector('app-status-pill')?.textContent).toContain('Entry');
    expect(signalTable.textContent).not.toContain('trend is up');
    signalTable.querySelector<HTMLButtonElement>('button.row-toggle')!.click();
    fixture.detectChanges();
    expect(signalTable.querySelector('tr.detail-row')?.textContent).toContain('trend is up');
    expect(auditTable(signalTable)).toEqual([]);
    // Strategies by name, never by raw id (UX-27).
    expect(el.textContent).toContain('Momentum 3fa9');
    expect(el.textContent).not.toContain('momentum_3fa9c21b');
    // A titled strategy shows the title the API sends.
    expect(el.textContent).toContain('Simple trend');
    expect(el.textContent).not.toContain('starter_trend');
    expect(el.querySelector('app-side-tag')).not.toBeNull();

    // Toggles redraw without a new request.
    const fills = [...el.querySelectorAll<HTMLInputElement>('.toggle input')].find((i) =>
      i.parentElement?.textContent?.includes('Fills'),
    )!;
    fills.click();
    fixture.detectChanges();
    await tick(5);
    expect(engine.lastPrice!.markers.map((m) => m.kind)).toEqual(['entry']);

    // A new range asks for more bars.
    const threeYears = [...el.querySelectorAll<HTMLButtonElement>('.seg')].find(
      (b) => b.textContent?.trim() === '3Y',
    )!;
    threeYears.click();
    fixture.detectChanges();
    const wider = await nextRequest(http, '/api/charts/UP.US');
    expect(limitOf(wider.request.urlWithParams)).toBe(String(1_099 + 199));
    wider.flush(view(400));
    const wideCmp = await nextRequest(http, '/api/charts/compare');
    expect(param(wideCmp.request.urlWithParams, 'limit')).toBe(String(1_099 + 199));
    wideCmp.flush(comparison(['UP.US']));
    await tick(5);
  });

  async function settle(fixture: { detectChanges(): void }) {
    for (let i = 0; i < 3; i++) {
      await tick(5);
      fixture.detectChanges();
    }
  }

  it('stamps live fills, names the instrument, says how fresh the bars are and offers Watch', async () => {
    const fixture = await render('UP.US');
    (await nextRequest(http, '/api/charts/UP.US')).flush({
      ...view(300),
      name: 'Up Corp',
      trading: 'live',
      stale: true,
      last_session: '2025-12-01',
      day_change_since: '2025-10-27T20:00:00Z',
    });
    (await nextRequest(http, '/api/charts/compare')).flush(comparison(['UP.US']));
    await settle(fixture);
    const el: HTMLElement = fixture.nativeElement;
    // MKT-5: live fills are brass marks, and the key and the fills list say LIVE in text.
    expect(engine.lastPrice!.markers[0]).toEqual({
      time: engine.lastPrice!.candles.at(-1)!.time,
      kind: 'buy',
      text: 'B',
      live: true,
    });
    expect(el.querySelector('.key .fills-mode')?.textContent).toContain('LIVE');
    expect(el.querySelector('#fills-title app-mode-stamp')?.textContent).toContain('LIVE');
    // COPY-9: the name comes first, so the ticker is never the only label.
    expect(el.querySelector('.standfirst')?.textContent).toMatch(/^Up Corp\. Daily candles/);
    // MKT-8: the newest bar is older than the last closed session.
    const fresh = el.querySelector('.freshness')!;
    expect(fresh.getAttribute('data-tone')).toBe('warn');
    expect(fresh.textContent).toContain('Stale: the newest bar is');
    // DATA-4: the session is open, so the day change runs since the previous close.
    expect(el.querySelector('.day-change .change-label')?.textContent).toMatch(/^since /);
    // MKT-12: the bars as a table behind a native disclosure.
    const table = el.querySelector('details.bars-table')!;
    expect(table.querySelector('summary')?.textContent?.trim()).toBe('Prices as a table');
    expect(table.querySelectorAll('tbody tr').length).toBe(10);
    // NAV-10: one tap to watch the ticker.
    expect(el.querySelector('app-watch-button button')?.textContent).toContain('Watch');
  });

  it('a paper book says PAPER and a fresh series states its newest bar', async () => {
    const fixture = await render('UP.US');
    (await nextRequest(http, '/api/charts/UP.US')).flush({ ...view(300), trading: 'paper' });
    (await nextRequest(http, '/api/charts/compare')).flush(comparison(['UP.US']));
    await settle(fixture);
    const el: HTMLElement = fixture.nativeElement;
    expect(engine.lastPrice!.markers[0].live).toBeUndefined();
    expect(el.querySelector('.key .fills-mode')?.textContent).toContain('PAPER');
    const fresh = el.querySelector('.freshness')!;
    expect(fresh.getAttribute('data-tone')).toBeNull();
    expect(fresh.textContent?.trim()).toMatch(/^Newest bar /);
    expect(el.querySelector('.day-change .change-label')?.textContent).toBe('last session');
  });

  it('offers Fetch data on a chart without prices, then draws what came (MKT-10)', async () => {
    const jobs = TestBed.inject(JobsService);
    const track = vi
      .spyOn(jobs, 'track')
      .mockReturnValue({ finished: Promise.resolve({ status: 'succeeded' }) } as never);
    const fixture = await render('NEW.US');
    (await nextRequest(http, '/api/charts/NEW.US')).flush({
      ...view(0),
      ticker: 'NEW.US',
      fills: [],
      signals: [],
    });
    (await nextRequest(http, '/api/charts/compare')).flush({
      ...comparison([]),
      missing: ['NEW.US'],
    });
    await settle(fixture);
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('app-empty-state')?.textContent).toContain(
      'Stonks has no prices for NEW.US.',
    );
    const fetch = [...el.querySelectorAll<HTMLButtonElement>('app-empty-state button')].find(
      (b) => b.textContent?.trim() === 'Fetch data',
    )!;
    fetch.click();
    const queued = await nextRequest(http, '/api/charts/NEW.US/fetch', 'POST');
    queued.flush({ id: 'job_1', kind: 'chart_fetch', status: 'queued' });
    const again = await nextRequest(http, '/api/charts/NEW.US');
    expect(track).toHaveBeenCalledWith('job_1', expect.anything());
    again.flush(view(300));
    // The days to compare are known only now.
    (await nextRequest(http, '/api/charts/compare')).flush(comparison(['UP.US']));
    await settle(fixture);
    expect(engine.lastPrice!.candles.length).toBe(300);
  });

  it('offers to open a paper portfolio where your fills would be, with no portfolio (UX-13)', async () => {
    const fixture = await render('UP.US', []);
    (await nextRequest(http, '/api/charts/UP.US')).flush(view(300));
    (await nextRequest(http, '/api/charts/compare')).flush(comparison(['UP.US']));
    for (let i = 0; i < 3; i++) {
      await tick(5);
      fixture.detectChanges();
    }
    const el: HTMLElement = fixture.nativeElement;
    const link = el.querySelector<HTMLAnchorElement>('app-no-book a');
    expect(link?.textContent?.trim()).toBe('Open a paper portfolio');
    expect(link?.getAttribute('href')).toBe('/welcome?step=portfolio');
  });

  it('compares tickers on one scale and draws rolling Sharpe and drawdown (13.5)', async () => {
    const fixture = await render('UP.US', undefined, 'msft.us,UP.US');
    (await nextRequest(http, '/api/charts/UP.US')).flush(view(300));
    const cmp = await nextRequest(http, '/api/charts/compare');
    // the chart's own ticker first, itself dropped from ?vs=
    expect(param(cmp.request.urlWithParams, 'tickers')).toBe('UP.US,MSFT.US');
    expect(param(cmp.request.urlWithParams, 'window')).toBe('63');
    cmp.flush(comparison(['UP.US', 'MSFT.US']));
    for (let i = 0; i < 3; i++) {
      await tick(5);
      fixture.detectChanges();
    }
    const el: HTMLElement = fixture.nativeElement;
    const drawn = engine.series.map((s) => s.map((x) => x.id));
    expect(drawn).toContainEqual(['cmp-UP.US', 'cmp-MSFT.US']);
    expect(drawn).toContainEqual(['sharpe', 'drawdown']);
    const rows = [...el.querySelectorAll('.figures-table tbody tr')].map((r) =>
      [...r.children].map((c) => c.textContent?.trim()),
    );
    expect(rows[0]).toEqual(['UP.US', '+39.00%', '0.00%', '1.5']);
    expect(rows[1][0]).toBe('MSFT.US');
    expect(tickerChips(el, 'compare-ticker')).toEqual(['MSFT.US']);
    expect(el.querySelector('[aria-label="Remove MSFT.US"]')).not.toBeNull();

    // add a ticker from the field; the chart's own ticker never joins
    setTickers(fixture, 'compare-ticker', ['MSFT.US', 'UP.US', 'SPY.US']);
    const more = await nextRequest(http, '/api/charts/compare');
    expect(param(more.request.urlWithParams, 'tickers')).toBe('UP.US,MSFT.US,SPY.US');
    more.flush(comparison(['UP.US', 'MSFT.US', 'SPY.US']));
    await tick(5);
    fixture.detectChanges();

    // remove one, and a longer Sharpe window asks again
    el.querySelector<HTMLButtonElement>('[aria-label="Remove MSFT.US"]')!.click();
    fixture.detectChanges();
    const fewer = await nextRequest(http, '/api/charts/compare');
    expect(param(fewer.request.urlWithParams, 'tickers')).toBe('UP.US,SPY.US');
    fewer.flush(comparison(['UP.US', 'SPY.US']));
    await tick(5);
    fixture.detectChanges();
    const sixMonths = [
      ...el.querySelectorAll<HTMLButtonElement>('[aria-label="Sharpe window"] .seg'),
    ].find((b) => b.textContent?.trim() === '6M')!;
    sixMonths.click();
    fixture.detectChanges();
    const longer = await nextRequest(http, '/api/charts/compare');
    expect(param(longer.request.urlWithParams, 'window')).toBe('126');
    longer.flush(comparison(['UP.US', 'SPY.US'], 40, 126));
    await tick(5);
  });

  it('says one change for the ticker, dividends in, under the title and in Compare (U-23)', async () => {
    // By hand: 100 on 1 January, 109 on 10 January, and a 4% dividend in
    // between: the adjusted first close is 96, so 109 / 96 - 1 = +13.54%.
    const paid = view(10);
    paid.bars[0].adj_close = 96;
    const fixture = await render('UP.US', undefined, 'MSFT.US');
    (await nextRequest(http, '/api/charts/UP.US')).flush(paid);
    const cmp = await nextRequest(http, '/api/charts/compare');
    expect(param(cmp.request.urlWithParams, 'start')).toBe('2025-01-01');
    const both = comparison(['UP.US', 'MSFT.US'], 10);
    both.series[0].total_return = 109 / 96 - 1;
    cmp.flush(both);
    await settle(fixture);
    const el: HTMLElement = fixture.nativeElement;
    const range = [...el.querySelectorAll('.quote .change-label')].at(-1)!;
    // Ten days of prices are never called a year.
    const from = formatDate('2025-01-01');
    expect(range.textContent).toBe(`since ${from}, dividends in`);
    expect(range.parentElement!.textContent).toContain('+13.54%');
    expect(el.querySelector('.figures-table tbody td')?.textContent?.trim()).toBe('+13.54%');
    expect(el.querySelector('#compare-title + .head-note')?.textContent).toBe(
      `Rebased to 100 on ${from}, dividends in`,
    );
    expect(el.querySelector('.standfirst')?.textContent).toContain(`Daily candles since ${from}`);
  });

  it('compares at once and keeps the place on the page when a ticker is added', async () => {
    // A phone: the compare panel starts below the screen, so it has not loaded.
    class NeverNear {
      observe = vi.fn();
      disconnect = vi.fn();
    }
    vi.stubGlobal('IntersectionObserver', NeverNear);
    try {
      const fixture = await render('UP.US');
      (await nextRequest(http, '/api/charts/UP.US')).flush(view(300));
      await tick(5);
      http.expectNone((r) => r.url.split('?')[0] === '/api/charts/compare');
      const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);

      setTickers(fixture, 'compare-ticker', ['MSFT.US']);
      const cmp = await nextRequest(http, '/api/charts/compare');
      expect(param(cmp.request.urlWithParams, 'tickers')).toBe('UP.US,MSFT.US');
      // Every navigation scrolls to the top unless it says not to.
      expect(navigate).toHaveBeenLastCalledWith([], expect.objectContaining({ scroll: 'manual' }));
      cmp.flush(comparison(['UP.US', 'MSFT.US']));
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('opens the chart of the ticker picked in the finder', async () => {
    const fixture = await render();
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    setTickers(fixture, 'chart-ticker', ['AAPL.US']);
    expect(navigate).toHaveBeenCalledWith(['/charts', 'AAPL.US']);
    setTickers(fixture, 'chart-ticker', []);
    expect(navigate).toHaveBeenLastCalledWith(['/charts']);
  });

  it('asks for a ticker when none is open', async () => {
    const fixture = await render();
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.textContent).toContain('Pick a ticker');
    http.expectNone((r) => r.url.startsWith('/api/charts'));
  });

  it('says how to load prices when there are none', async () => {
    const fixture = await render('NEW.US');
    (await nextRequest(http, '/api/charts/NEW.US')).flush({
      ...view(0),
      bars: [],
      fills: [],
      signals: [],
      portfolio_id: null,
    });
    (await nextRequest(http, '/api/charts/compare')).flush({
      start: null,
      end: null,
      window: 63,
      series: [],
      missing: ['NEW.US'],
    });
    await tick(5);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.textContent).toContain('No prices yet');
    // A trader cannot update data on the Data page: no dead end there, but
    // Fetch data right here (REQ-UNIV-MKT-10).
    expect(el.querySelector('a[href="/data"]')).toBeNull();
    expect(el.querySelector('app-empty-state button')?.textContent?.trim()).toBe('Fetch data');
  });

  it('shows the alert that opened the page, only for a link that names one', async () => {
    const fixture = await render('up.us');
    fixture.componentRef.setInput('alert', 'price.12');
    fixture.detectChanges();
    (await nextRequest(http, '/api/charts/UP.US')).flush(view(30));
    (await nextRequest(http, '/api/alert-triggers/price.12')).flush(trigger());
    await tick(5);
    http.match((r) => r.url.startsWith('/api/charts/compare'));
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('app-alert-callout')?.textContent).toContain('Rises above $250.00');
    fixture.componentRef.setInput('alert', undefined);
    fixture.detectChanges();
    expect(el.querySelector('app-alert-callout')).toBeNull();
  });
});
