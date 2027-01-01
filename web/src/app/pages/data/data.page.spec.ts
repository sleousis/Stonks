import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type {
  BarSeries,
  CoverageRow,
  DataHoldsView,
  IngestRunView,
  InstrumentView,
  Page,
  PriceFreshness,
} from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import { auditTable } from '../../shared/ui/data-table/table-audit';
import { nextRequest, tick } from '../../../testing/http';
import { setTickers } from '../../../testing/ticker-field';
import { DataPage } from './data.page';

function page<T>(items: T[]): Page<T> {
  return { items, total: items.length, limit: 25, offset: 0 };
}

const daysAgo = (n: number) => new Date(Date.now() - n * 86_400_000).toISOString();

const INSTRUMENTS = page<InstrumentView>([
  {
    id: 'AAPL.US',
    name: 'Apple Inc',
    asset_class: 'equity',
    exchange: 'US',
    currency: 'USD',
    sector: null,
    industry: null,
    is_delisted: false,
  },
]);

const COVERAGE = page<CoverageRow>([
  {
    ticker: 'AAPL.US',
    interval: '1d',
    first_bar: daysAgo(400),
    last_bar: daysAgo(1),
    rows: 280,
    source: 'yahoo',
    run_id: 7,
    freshness: 'fresh',
    missed_sessions: 0,
  },
  {
    ticker: 'MSFT.US',
    interval: '1d',
    first_bar: daysAgo(400),
    last_bar: daysAgo(40),
    rows: 250,
    freshness: 'old',
    missed_sessions: 28,
  },
]);

const FRESH: PriceFreshness = {
  tickers: 9000,
  fresh: 8999,
  behind: 1,
  fresh_to: '2026-12-03',
  oldest: '2026-11-02',
  stored: 9400,
};

const RUNS = page<IngestRunView>([
  {
    id: 3,
    source: 'eodhd',
    kind: 'prices',
    started_at: daysAgo(1),
    finished_at: daysAgo(1),
    tickers_ok: 1,
    tickers_failed: 1,
    status: 'partial',
    error: 'MSFT.US: HTTP 404',
  },
]);

const BARS: BarSeries = {
  data_as_of: null,
  ticker: 'AAPL.US',
  interval: '1d',
  truncated: false,
  bars: [
    {
      timestamp: '2026-09-24T00:00:00Z',
      open: 1,
      high: 1,
      low: 1,
      close: 100,
      adj_close: 100,
      volume: 10,
    },
    {
      timestamp: '2026-09-25T00:00:00Z',
      open: 1,
      high: 1,
      low: 1,
      close: 110,
      adj_close: 110,
      volume: 12,
    },
  ],
};

const HOLDS: DataHoldsView = {
  halt: null,
  held_orders: [],
  held_tickers: [
    {
      ticker: 'AAPL.US',
      live: true,
      books: [{ portfolio_id: 'p', portfolio_name: 'Savings', live: true }],
    },
    {
      ticker: 'MSFT.US',
      live: false,
      books: [{ portfolio_id: 'q', portfolio_name: 'Practice', live: false }],
    },
  ],
};

const JOBS = [
  {
    job: 'ingest_prices',
    title: 'Prices',
    last_success_at: new Date().toISOString(),
    age_seconds: 60,
    last_run_at: new Date().toISOString(),
    last_status: 'succeeded',
  },
  {
    job: 'ingest_borrow',
    title: 'Borrow rates',
    last_success_at: null,
    age_seconds: null,
    last_run_at: new Date().toISOString(),
    last_status: 'failed',
  },
];

describe('DataPage', () => {
  let fixture: ComponentFixture<DataPage>;
  let http: HttpTestingController;
  let chart: FakeChartEngine;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    await tick();
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
  }

  beforeEach(async () => {
    chart = new FakeChartEngine();
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideFakeChart(chart),
        provideRouter([]),
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(DataPage);
    el = fixture.nativeElement;
    fixture.detectChanges();

    (await nextRequest(http, '/api/catalog/intervals')).flush([
      { code: '1d', is_intraday: false, seconds: 86_400 },
      { code: '5m', is_intraday: true, seconds: 300 },
    ]);
    (await nextRequest(http, '/api/data/holds')).flush(HOLDS);
    (await nextRequest(http, '/api/market/instruments')).flush(INSTRUMENTS);
    // One small answer for the lead and one page of rows (REQ-DATA-PERF-1).
    (await nextRequest(http, '/api/market/price-freshness')).flush(FRESH);
    const coverage = await nextRequest(http, '/api/market/coverage');
    expect(coverage.request.urlWithParams).toContain('limit=25');
    coverage.flush(COVERAGE);
    // Below the first view nothing loads until it is in (REQ-DATA-PERF-1).
    await settle();
    expect(el.querySelector('app-price-panel, app-ingest-panel, app-data-jobs-panel')).toBeNull();
    http.expectNone((r) => r.url.startsWith('/api/data/jobs'));
    // One of its reads is out, so nothing is drawn that it could push (REQ-UX-PAGE-8).
    const content = el.querySelector<HTMLElement>('app-first-view .content')!;
    expect(content.hidden).toBe(true);
    (await nextRequest(http, '/api/ingest/runs')).flush(RUNS);
    await settle();
    expect(content.hidden).toBe(false);
    (await nextRequest(http, '/api/sources')).flush([
      { id: 'eodhd', configured: true, default: true, detail: null },
    ]);
    (await nextRequest(http, '/api/data/jobs')).flush(JOBS);
    await settle();
  });

  it('shows when each scheduled data job last worked (REQ-DATA-FRESH-9)', () => {
    const jobs = el.querySelector('[aria-labelledby="jobs-title"]')!;
    const rows = [...jobs.querySelectorAll('tbody tr')].map((r) => r.textContent);
    expect(rows[0]).toContain('Prices');
    expect(rows[0]).toContain('Worked');
    expect(rows[1]).toContain('Borrow rates');
    expect(rows[1]).toContain('Never');
    expect(rows[1]).toContain('Failed');
  });

  it('links to the stored universes from the update basket (F63)', () => {
    const link = el.querySelector('app-ingest-panel a[href="/universes"]');
    expect(link?.textContent).toContain('Universes');
    // One Update action, no Refresh: the page refreshes itself (F63, F119).
    const header = el.querySelector('app-page-header')!;
    expect(header.querySelector('button')).toBeNull();
    expect(header.querySelector('app-updated-ago')).not.toBeNull();
  });

  it('opens the Prices and Data quality views from one tab row', () => {
    const tabs = [...el.querySelectorAll('app-data-tabs a')].map((a) => a.getAttribute('href'));
    // Backfill is for admins, as its route is. Data quality is for everyone.
    expect(tabs).toEqual(['/data', '/ops/data-quality']);
  });

  it('leads with price freshness and warns when tickers failed', () => {
    expect(el.querySelector('.standfirst')?.textContent).toContain(
      '8999 of 9000 tickers have fresh daily prices. 1 is behind, the oldest at 2026-11-02.',
    );
    expect(el.querySelector('.standfirst')?.textContent).not.toContain('The last update of');
    const strip = el.querySelector('.summary-strip')!;
    expect(strip.textContent).toContain('Tickers failed');
    expect(strip.textContent).toContain('Partly done');
    const band = el.querySelector('.band-warn')!;
    expect(band.textContent).toContain('The last update had tickers that failed.');
    expect(band.querySelector('a[href="/ops/data-quality"]')).not.toBeNull();
  });

  it('shows coverage with a freshness pill per series', () => {
    const coverage = el.querySelector('[aria-labelledby="coverage-title"]')!;
    expect(coverage.textContent).toContain('AAPL.US');
    expect(coverage.textContent).toContain('Fresh');
    expect(coverage.textContent).toContain('Old');
    expect(coverage.querySelector('.behind')?.textContent).toBe('28 trading days behind');
    // The Prices count shows on phones too, as before the redesign.
    const prices = [...coverage.querySelectorAll('td')].find(
      (td) => (td as HTMLElement).dataset['label'] === 'Prices',
    )!;
    expect(prices.classList).not.toContain('hide-phone');
    // Charts is the price viewer: the ticker opens there (F64).
    const open = [...coverage.querySelectorAll('a')].find((a) =>
      a.textContent?.replace(/\s+/g, ' ').includes('AAPL.US, Daily, open in Charts'),
    );
    expect(open?.getAttribute('href')).toBe('/charts/AAPL.US');
    expect(auditTable(coverage)).toEqual([]);
    // The row's detail names the source and the update that last wrote it.
    coverage.querySelector<HTMLButtonElement>('.row-toggle')!.click();
    fixture.detectChanges();
    const detail = coverage.textContent!.replace(/\s+/g, ' ');
    expect(detail).toContain('Last written by Yahoo Finance');
    expect(detail).not.toContain('update 7');
  });

  it('shows data updates with status and error text in trader words', () => {
    const runs = el.querySelector('[aria-labelledby="runs-title"]')!;
    expect(runs.textContent).toContain('Partly done');
    expect(runs.textContent).toContain('Daily prices');
    expect(runs.textContent).toContain('EODHD');
    expect(runs.textContent).not.toMatch(/\b(partial|eodhd)\b/);
    // The provider's error text sits in the row's detail, not in a cell.
    expect(runs.querySelector('tbody')?.textContent).not.toContain('MSFT.US: HTTP 404');
    runs.querySelector<HTMLButtonElement>('.row-toggle')!.click();
    fixture.detectChanges();
    expect(runs.textContent).toContain('MSFT.US: HTTP 404');
    expect(auditTable(runs)).toEqual([]);
  });

  it('ingest is absent from the Data page', () => {
    expect(el.textContent).not.toMatch(/ingest/i);
    expect(el.textContent).not.toContain('Run #');
    expect(el.textContent).toContain('Update data');
    expect(el.textContent).toContain('Data updates');
  });

  it('marks the series a live portfolio holds (REQ-DATA-FRESH-8)', () => {
    const rows = [...el.querySelectorAll('app-coverage-panel tbody tr')];
    const row = (ticker: string) => rows.find((r) => r.textContent?.includes(ticker))!;
    expect(row('AAPL.US').querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
    expect(row('MSFT.US').querySelector('app-mode-stamp')).toBeNull();
  });

  it('shows a word in every freshness pill and the prices as a table (REQ-DATA-SURF-13)', async () => {
    const pills = [...el.querySelectorAll('app-coverage-panel app-status-pill')];
    expect(pills.map((p) => p.textContent?.trim()).sort()).toEqual(['Fresh', 'Old']);

    el.querySelector<HTMLButtonElement>('app-instrument-search button.pick')!.click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/market/coverage')).flush(page([COVERAGE.items[0]]));
    (await nextRequest(http, '/api/market/bars')).flush(BARS);
    await settle();
    const fold = el.querySelector<HTMLDetailsElement>('app-price-panel details.as-table')!;
    expect(fold.querySelector('summary')!.textContent).toContain('Show the prices as a table');
    fold.open = true;
    fold.dispatchEvent(new Event('toggle'));
    await settle();
    expect(auditTable(fold)).toEqual([]);
    const days = [...fold.querySelectorAll('tbody tr')].map((r) => r.textContent);
    expect(days[0]).toContain('2026-09-25');
    expect(days[1]).toContain('2026-09-24');
  });

  it('charts a ticker picked from the search and narrows coverage to it', async () => {
    const pick = el.querySelector<HTMLButtonElement>('app-instrument-search button.pick')!;
    pick.click();
    fixture.detectChanges();

    const coverage = await nextRequest(http, '/api/market/coverage');
    expect(coverage.request.urlWithParams).toContain('ticker=AAPL.US');
    coverage.flush(page([COVERAGE.items[0]]));
    const bars = await nextRequest(http, '/api/market/bars');
    expect(bars.request.urlWithParams).toContain('ticker=AAPL.US');
    expect(bars.request.urlWithParams).toContain('interval=1d');
    bars.flush(BARS);
    await settle();
    await tick(10);

    expect(el.querySelector('[aria-labelledby="price-title"]')!.textContent).toContain('+10.00%');
    expect(chart.last?.[0].points).toEqual([
      { time: '2026-09-24', value: 100 },
      { time: '2026-09-25', value: 110 },
    ]);
  });

  it('brings the prices into view after a pick below desktop', async () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    const scroll = vi.fn();
    const title = el.querySelector<HTMLElement>('#price-title')!;
    title.scrollIntoView = scroll;
    el.querySelector<HTMLButtonElement>('app-instrument-search button.pick')!.click();
    fixture.detectChanges();
    expect(scroll).toHaveBeenCalledWith({ block: 'start' });
    (await nextRequest(http, '/api/market/coverage')).flush(page([COVERAGE.items[0]]));
    (await nextRequest(http, '/api/market/bars')).flush(BARS);
    await settle();
    vi.unstubAllGlobals();
  });

  it('stays put after a pick on desktop, where the prices are beside the list', async () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    const scroll = vi.fn();
    el.querySelector<HTMLElement>('#price-title')!.scrollIntoView = scroll;
    el.querySelector<HTMLButtonElement>('app-instrument-search button.pick')!.click();
    fixture.detectChanges();
    expect(scroll).not.toHaveBeenCalled();
    (await nextRequest(http, '/api/market/coverage')).flush(page([COVERAGE.items[0]]));
    (await nextRequest(http, '/api/market/bars')).flush(BARS);
    await settle();
    vi.unstubAllGlobals();
  });

  it('finds an instrument with the shared ticker field, never a plain text box', async () => {
    expect(el.querySelector('input[type="search"]#instrument-q')).toBeNull();
    setTickers(fixture, 'instrument-q', ['AAPL.US']);
    const reqs: string[] = [];
    for (let i = 0; i < 50 && reqs.length < 3; i++) {
      for (const r of http.match(() => true)) {
        reqs.push(r.request.urlWithParams);
        const path = r.request.url.split('?')[0];
        r.flush(
          path === '/api/market/instruments'
            ? INSTRUMENTS
            : path === '/api/market/coverage'
              ? page([COVERAGE.items[0]])
              : BARS,
        );
      }
      await tick(1);
    }
    expect(reqs.some((u) => u.includes('/api/market/instruments') && u.includes('q=AAPL.US'))).toBe(
      true,
    );
    // Picking it also shows it on the page.
    expect(
      reqs.some((u) => u.includes('/api/market/coverage') && u.includes('ticker=AAPL.US')),
    ).toBe(true);
    await settle();
  });

  it('keeps the last good data on screen with its age when a refresh fails (REQ-DATA-SURF-12)', async () => {
    const later = vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 5 * 60_000);
    el.ownerDocument.dispatchEvent(new Event('visibilitychange'));
    const broken = { status: 500, statusText: 'Server Error' };
    const failed = new Set<string>();
    for (let i = 0; i < 60; i++) {
      for (const r of http.match(() => true)) {
        failed.add(r.request.url.split('?')[0]);
        const lead = r.request.url.includes('price-freshness');
        if (lead) r.flush(FRESH);
        else r.flush({ title: 'x', status: 500, detail: 'boom' }, broken);
      }
      await tick(1);
      fixture.detectChanges();
    }
    expect(failed).toContain('/api/market/coverage');
    for (const [panel, text] of [
      ['app-coverage-panel', 'MSFT.US'],
      ['app-instrument-search', 'Apple Inc'],
      ['app-ingest-runs-panel', 'Partly done'],
      ['app-data-jobs-panel', 'Borrow rates'],
    ]) {
      const part = el.querySelector(panel)!;
      expect(part.textContent, panel).toContain(text);
      expect(part.querySelector('app-error-state'), panel).toBeNull();
      const note = part.querySelector('app-refresh-note')!;
      expect(note.textContent, panel).toMatch(
        /Could not refresh. This is what loaded (5m ago|just now)/,
      );
      expect(note.querySelector('[data-tone="warn"]'), panel).not.toBeNull();
      expect(note.querySelector('button')?.textContent, panel).toContain('Try again');
    }
    later.mockRestore();
  });
});
