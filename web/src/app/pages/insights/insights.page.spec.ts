import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { auditTable } from '../../shared/ui/data-table/table-audit';
import { SessionService } from '../../core/auth/session.service';
import { FeatureFlagsService } from '../../core/features/feature-flags.service';
import { formatDate } from '../../core/format/format';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../testing/http';
import {
  AGREEMENT,
  INSIGHTS,
  LOOK_THROUGH,
  SNAPSHOTS,
  TOTALS,
  VALUE_CHANGE,
} from './insights.fixtures';
import { InsightsPage, agreementLine } from './insights.page';

describe('InsightsPage', () => {
  let fixture: ComponentFixture<InsightsPage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let admin: boolean;
  let totalsBody: typeof TOTALS = TOTALS;
  let insightsBody: typeof INSIGHTS = INSIGHTS;
  const selected = signal<string | null>(null);
  const live = signal(false);
  const seen: string[] = [];
  const PNL = {
    strategy_id: null,
    rows: [
      {
        day: '2026-12-03',
        total_value: 100_000,
        daily_change: null,
        daily_return: null,
        cumulative_return: 0,
        drawdown: 0,
      },
      {
        day: '2026-12-04',
        total_value: 101_000,
        daily_change: 1_000,
        daily_return: 0.01,
        cumulative_return: 0.01,
        drawdown: 0,
      },
    ],
    as_of: '2026-12-04',
    stale: false,
    costs: { market: 1_020, fees: 12, financing: 3, slippage: 5, total: 1_000 },
    corrections: [] as object[],
  };
  let pnlBody: typeof PNL = PNL;

  function setup(): void {
    TestBed.configureTestingModule({
      imports: [InsightsPage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: PortfolioContextService,
          useValue: {
            selectedId: selected,
            settled: () => true,
            live,
            current: () => ({ base_currency: 'USD' }),
            state: () => 'ready',
            noBook: () => false,
            query: () => (selected() ? { portfolio_id: selected() } : {}),
          },
        },
        { provide: SessionService, useValue: { can: () => admin } },
        { provide: FeatureFlagsService, useValue: { on: () => true } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(InsightsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
  }

  beforeEach(() => {
    admin = false;
    insightsBody = INSIGHTS;
    selected.set(null);
    live.set(false);
    seen.length = 0;
    pnlBody = PNL;
  });

  afterEach(() => http.verify());

  function respond(req: TestRequest): void {
    const url = new URL(req.request.urlWithParams, 'http://localhost');
    seen.push(url.pathname + url.search);
    switch (url.pathname) {
      case '/api/insights':
        return req.flush(insightsBody);
      case '/api/insights/agreement':
        return req.flush(AGREEMENT);
      case '/api/insights/look-through':
        return req.flush(LOOK_THROUGH);
      case '/api/insights/value-change':
        return req.flush(VALUE_CHANGE);
      case '/api/insights/totals':
        return req.flush(totalsBody);
      case '/api/portfolio/snapshots':
        return req.flush(SNAPSHOTS);
      case '/api/pnl':
        return req.flush(pnlBody);
      default:
        throw new Error(`unexpected request ${url.pathname}`);
    }
  }

  async function flushAll(): Promise<void> {
    for (let i = 0; i < 6; i++) {
      http.match(() => true).forEach(respond);
      await tick(5);
      fixture.detectChanges();
    }
  }

  it('shows the value, exposure, allocation and returns of the book', async () => {
    setup();
    await flushAll();
    const text = el.textContent ?? '';
    // Portfolio > Overview (F32).
    expect(el.querySelector('h1')?.textContent?.trim()).toBe('Portfolio overview');
    // BOOKS-X-1: the portfolio's PAPER or LIVE stamp sits next to the title.
    expect(el.querySelector('app-page-header .title-row app-book-stamp')).not.toBeNull();
    expect(text).toContain('$100,000.00');
    expect(text).toContain('1.12');
    expect(text).toContain('Against SPY.US');
    // Asset classes read as words (M6).
    expect(text).toContain('Equity');
    expect(text).toContain('70.0%');
    expect(text).toContain('Since the start');
    // Money changes carry their sign (UX-58).
    // One day-change format on Today, Dashboard and Insights (M2).
    expect(text).toMatch(/\+\$420\.00 \(\+[\d.]+%\) (today|on \w+|last session)/);
    expect(el.querySelector('.figures dd.gain')?.textContent).toContain('+$420.00');
    expect(text).toContain('No saved value to start from');
    expect(text).not.toContain('n/a');
    expect(text).toContain('Beta covers 90% of the holdings.');
    expect(el.querySelector('.tile-value .live, .tile-value.live')).toBeNull();
    // The allocation grid names its rows for screen readers.
    expect(el.querySelector('table.slices caption')?.textContent).toContain('Allocation by');
  });

  it('shows time and money weighted returns with deposits left out', async () => {
    setup();
    await flushAll();
    const returns = el.querySelector('section[aria-labelledby="returns-title"]')!.textContent!;
    // One figure per period: the money change, the return small under it.
    // What the portfolio made: 1,000 more value less the 580 paid in (U-04).
    expect(returns).toContain('+$420.00');
    expect(returns).not.toContain('+$1,000.00');
    expect(returns).toContain('Net deposits +$580.00, left out');
    expect(returns).toContain('No saved value to start from');
    expect(returns).toContain('+0.4%');
    expect(returns).not.toContain('Return +');
    expect(returns).not.toMatch(/\(\+[\d.]+%\)/);
    expect(returns).toContain('Money-weighted, per year');
    // Each figure names its method and its days, the benchmark stands beside
    // it, and "annualized" is there only for the figure per year.
    const start = formatDate('2026-09-24');
    const end = formatDate('2026-09-25');
    expect(returns).toContain(`TWR, ${start} to ${end}`);
    expect(returns).toContain('SPY.US +0.3%');
    expect(returns.match(/annualized/g)).toHaveLength(1);
    expect(returns).toContain(`MWR, ${formatDate('2025-09-01')} to ${end}, annualized`);
    // The inputs' own days (REQ-BOOKS-X-12).
    const asOf = el.querySelector('.as-of')!.textContent!;
    expect(asOf).toContain(`Prices up to ${end}.`);
    expect(asOf).toContain(`Exchange rates of ${start}.`);
    expect(returns).toContain('+8.5%');
    expect(returns).toContain('+$5,000.00');
    // This person may not write, so the link offers only the reading (REQ-BOOKS-ROLE-2).
    expect(returns).toContain('See deposits and withdrawals');
    expect(returns).not.toContain('Record a deposit or withdrawal');
    expect(el.textContent).not.toContain('Value in');
  });

  it('offers to record a deposit to someone who may write', async () => {
    admin = true;
    setup();
    await flushAll();
    const returns = el.querySelector('section[aria-labelledby="returns-title"]')!.textContent!;
    expect(returns).toContain('Record a deposit or withdrawal');
  });

  it('names a money-weighted return under a year as since the start (REQ-BOOKS-PNL-8)', async () => {
    insightsBody = { ...INSIGHTS, mwr: 0.1, mwr_annualized: false };
    setup();
    await flushAll();
    const returns = el.querySelector('section[aria-labelledby="returns-title"]')!.textContent!;
    expect(returns).toContain('Money-weighted, since the start');
    expect(returns).not.toContain('per year');
    expect(returns).toContain('+10.0%');
  });

  it('says not enough history for every return of a one-snapshot book (REQ-BOOKS-PNL-14)', async () => {
    insightsBody = {
      ...INSIGHTS,
      enough_history: false,
      mwr: null,
      mwr_annualized: null,
      pnl: INSIGHTS.pnl.map((p) => ({ ...p, change: null, change_pct: null, twr: null })),
    };
    setup();
    await flushAll();
    const section = el.querySelector('section[aria-labelledby="returns-title"]')!;
    const cells = section.querySelectorAll('dd');
    expect(cells.length).toBe(INSIGHTS.pnl.length + 2);
    const empty = section.querySelectorAll('.no-history');
    expect(empty.length).toBe(INSIGHTS.pnl.length + 1);
    for (const e of Array.from(empty)) expect(e.textContent).toContain('Not enough history');
    expect(section.textContent).not.toContain('0.0%');
  });

  it('lays out the time-weighted monthly returns as a heatmap (13.7)', async () => {
    setup();
    await flushAll();
    const panel = el.querySelector('section[aria-labelledby="months-title"]')!;
    expect(panel.querySelector('caption')?.textContent).toContain('deposits and withdrawals');
    const cells = [...panel.querySelectorAll('tbody td')].map((c) => c.textContent?.trim());
    expect(cells.slice(6, 9)).toEqual(['+1.2%', '-3.1%', '+0.4%']);
    expect(cells.at(-1)).toBe('-1.5%'); // the year compounded
    expect(panel.querySelector('td[data-tone="loss"]')?.getAttribute('data-strength')).toBe('2');
  });

  it('says how monthly returns fill in before the first month is measured', async () => {
    setup();
    for (let i = 0; i < 6; i++) {
      http
        .match(() => true)
        .forEach((req) => {
          if (new URL(req.request.url, 'http://localhost').pathname === '/api/insights') {
            req.flush({ ...INSIGHTS, monthly_returns: [{ month: '2026-09', value: null }] });
          } else respond(req);
        });
      await tick(5);
      fixture.detectChanges();
    }
    const panel = el.querySelector('section[aria-labelledby="months-title"]')!;
    expect(panel.querySelector('table')).toBeNull();
    expect(panel.textContent).toContain('never count as return');
  });

  it('switches the allocation between asset class, sector, currency and holding', async () => {
    setup();
    await flushAll();
    const holding = [...el.querySelectorAll<HTMLButtonElement>('[role=radio]')].find(
      (b) => b.textContent?.trim() === 'Holding',
    )!;
    holding.click();
    fixture.detectChanges();
    expect(holding.getAttribute('aria-checked')).toBe('true');
    const slices = el.querySelector('.slices')!.textContent ?? '';
    expect(slices).toContain('AAPL.US');
    expect(slices).not.toContain('Equity');
  });

  it('explains beta, gross and net exposure and the two returns where they show', async () => {
    setup();
    await flushAll();
    const text = el.textContent ?? '';
    expect(text).toContain('long minus short');
    expect(text).toContain('of holdings covered');
    const explain = el.querySelector('details.explain')!;
    expect(explain.querySelector('summary')?.textContent).toContain('What these figures mean');
    expect(explain.textContent).toContain('Gross exposure');
    expect(explain.textContent).toContain('Net exposure');
    expect(explain.textContent).toContain('Beta');
    // One help tip explains the two returns (F20): no worked example, no link away.
    expect(el.querySelector('.hint.example')).toBeNull();
    expect([...el.querySelectorAll('a')].some((a) => a.textContent?.includes('Why two'))).toBe(
      false,
    );
    const returnsHead = el.querySelector('section[aria-labelledby="returns-title"] .section-head');
    expect(returnsHead?.querySelector('app-help-tip')).not.toBeNull();
  });

  it('leaves risk to its own tab (F20)', async () => {
    setup();
    await flushAll();
    expect(el.querySelector('section[aria-labelledby="risk-title"]')).toBeNull();
    expect(el.textContent).not.toContain('Likely worst day');
  });

  it('says all of it when one class holds 99.5% or more (F126)', async () => {
    setup();
    for (let i = 0; i < 6; i++) {
      http
        .match(() => true)
        .forEach((req) => {
          if (new URL(req.request.url, 'http://localhost').pathname === '/api/insights') {
            req.flush({
              ...INSIGHTS,
              allocation: {
                ...INSIGHTS.allocation,
                asset_class: [{ key: 'cash', value: 100000, weight: 1 }],
              },
            });
          } else respond(req);
        });
      await tick(5);
      fixture.detectChanges();
    }
    expect(el.querySelector('app-page-header')?.textContent).toContain('All of it sits in cash.');
  });

  it('names a holding with no exchange rate, once (REQ-BOOKS-ST-2)', async () => {
    insightsBody = {
      ...INSIGHTS,
      currency: 'EUR',
      unpriced: ['AAA.US'],
      unconverted: ['7203.TSE'],
      fx_missing: ['GBP', 'JPY'],
      total_value_base: null,
      notes: [
        'JPY holdings are left out of the EUR total until an exchange rate is loaded.',
        'Returns and drawdown are left out until an exchange rate for a GBP deposit or withdrawal is loaded.',
      ],
    };
    setup();
    await flushAll();
    const partial = [...el.querySelectorAll('app-left-out-note.partial-note')];
    expect(partial.map((n) => n.textContent?.replace('Partial', '').trim())).toEqual([
      '1 holding has no price and is left out: AAA.US.',
      '1 holding has no exchange rate to EUR and is left out: 7203.TSE.',
    ]);
    // The value beside them is what could be converted, so nothing says there is none.
    expect(el.textContent).not.toContain('there is no total');
    const notes = el.querySelector('.notes')?.textContent ?? '';
    expect(notes).toContain('Returns and drawdown are left out');
    expect(notes).not.toContain('JPY holdings are left out');
  });

  it('lists what each strategy thinks of each holding, in words', async () => {
    setup();
    await flushAll();
    const agree = el.querySelector('.holdings')!.textContent ?? '';
    expect(agree).toContain('1 agrees, 1 disagrees');
    // Ids without the generated suffix read as they are; generated ones get a name.
    expect(agree).toContain('momentum-v3');
    expect(agree).toContain('agrees.');
    expect(agree).toContain('priced above fair value');
  });

  it('pages the snapshot history and sends the picked portfolio', async () => {
    selected.set('pf_2');
    setup();
    await flushAll();
    expect(el.textContent).toContain('30 snapshots');
    expect(
      seen.some((u) => u.startsWith('/api/insights?') && u.includes('portfolio_id=pf_2')),
    ).toBe(true);
    expect(seen.some((u) => u.includes('/api/portfolio/snapshots') && u.includes('limit=20'))).toBe(
      true,
    );
    // Each snapshot names its run by date, linked, never by its raw id (UX-27).
    const table = el.querySelector('section[aria-labelledby="history-title"] table')!;
    expect(table.textContent).not.toContain('t7');
    // The trading day it is for leads, not the minute the run saved it (m4).
    expect(table.querySelector('a[href="/orders/ticks/t7"]')?.textContent?.trim()).toBe(
      '2026-09-25',
    );
    // The save time is an audit detail: in each row's detail, not a column.
    const heads = [...table.querySelectorAll('thead th')].map((h) => h.textContent?.trim());
    expect(heads.some((h) => h?.startsWith('Saved at'))).toBe(false);
    expect(auditTable(table.closest('section')!)).toEqual([]);
  });

  it('shows totals across every book to admins only', async () => {
    setup();
    await flushAll();
    expect(seen.some((u) => u.startsWith('/api/insights/totals'))).toBe(false);
    expect(el.textContent).not.toContain('All portfolios');
  });

  it('shows admins the totals card with no holdings', async () => {
    admin = true;
    setup();
    await flushAll();
    expect(el.textContent).toContain('All portfolios');
    // Paper and real money apart, each in EUR, never added together.
    expect(el.textContent).toMatch(/Real money\s*€250,000\.00/);
    expect(el.textContent).toMatch(/Paper\s*€150,000\.00/);
    expect(el.textContent).not.toContain('400,000');
    expect(el.textContent).toContain('People');
    // what the sums were converted to, and at the rates of which day (REQ-UX-MONEY-10)
    expect(el.textContent).toContain('converted to EUR');
    expect(el.querySelector('[data-testid="totals-rates"]')?.textContent).toContain('2026-09-24');
  });

  it('shows no totals section while the sums are held back, never zeros (F125)', async () => {
    admin = true;
    totalsBody = {
      ...TOTALS,
      paper: { portfolios: 0, cash: 0, total_value: 0 },
      live: { portfolios: 0, cash: 0, total_value: 0 },
      suppressed: true,
    };
    try {
      setup();
      await flushAll();
      expect(el.textContent).not.toContain('All portfolios');
      expect(el.textContent).not.toContain('People');
    } finally {
      totalsBody = TOTALS;
    }
  });

  it('keeps other panels when insights fail', async () => {
    setup();
    for (let i = 0; i < 6; i++) {
      http
        .match(() => true)
        .forEach((req) => {
          if (req.request.url.endsWith('/api/insights')) {
            req.flush({ detail: 'boom' }, { status: 500, statusText: 'err' });
          } else respond(req);
        });
      await tick(5);
      fixture.detectChanges();
    }
    expect(el.textContent).toContain('Could not load insights');
    expect(el.textContent).toContain('1 agrees, 1 disagrees');
  });

  it('writes agreement counts in words', () => {
    expect(agreementLine({ ...AGREEMENT.holdings[0], agree: 2, disagree: 0 })).toBe(
      '2 agree, 0 disagree',
    );
  });
  it('says why the value changed for the shown portfolio (REQ-PORT-PNL-22)', async () => {
    selected.set('pf_2');
    setup();
    await flushAll();
    const why = el.querySelector('app-value-change')!;
    expect(why.textContent).toContain('Why the value changed');
    expect(why.textContent).toContain('+$1,000.00');
    expect(seen).toContain('/api/insights/value-change?portfolio_id=pf_2&period=inception');
    expect(el.textContent).not.toContain('Corrected days');
  });

  it('lists corrected days with what changed and who changed it (REQ-PORT-PNL-19)', async () => {
    pnlBody = {
      ...PNL,
      corrections: [
        {
          day: '2026-12-03',
          previous_value: 100_000,
          new_value: 99_500,
          change: -500,
          source: 'sync',
          tick_id: null,
          recorded_at: '2026-12-04T09:00:00Z',
        },
        {
          day: '2026-12-04',
          previous_value: 95_000,
          new_value: 99_000,
          change: 4_000,
          source: 'tick',
          tick_id: 't9',
          recorded_at: '2026-12-07T21:00:00Z',
          cause: 'split',
          ticker: 'NVDA.US',
          event_date: '2026-12-04',
        },
      ],
    };
    setup();
    await flushAll();
    const text = el.querySelector('.corrections')?.textContent ?? '';
    expect(text).toContain('$100,000.00 became $99,500.00 (a broker sync)');
    expect(text).toContain('$95,000.00 became $99,000.00 (a split of NVDA.US on');
  });

  it('says No P&L yet with the first run and no figures before a snapshot (REQ-PORT-PNL-17)', async () => {
    insightsBody = { ...INSIGHTS, taken_at: null };
    setup();
    await flushAll();
    expect(el.querySelector('app-empty-state')?.textContent).toContain('No P&L yet');
    expect(el.querySelector('app-empty-state')?.textContent).toContain(
      'Figures start with the first trading run',
    );
    expect(el.querySelector('app-stat-tile')).toBeNull();
    expect(el.textContent).not.toContain('Could not load');
  });

  it('marks the figures stale with the day of their prices (REQ-PORT-PNL-13)', async () => {
    pnlBody = { ...PNL, stale: true };
    setup();
    await flushAll();
    expect(el.querySelector('app-as-of .stale')?.textContent).toContain('As of');
    expect(el.querySelector('app-as-of .stale')?.textContent).toContain('No newer prices');
  });

  it('says the day when the last run is old or a rate was (REQ-BOOKS-ST-3)', async () => {
    insightsBody = { ...INSIGHTS, stale_day: '2026-11-30', fx_stale_day: '2026-11-20' };
    setup();
    await flushAll();
    const figures = el.querySelector('app-as-of .stale')?.textContent;
    expect(figures).toContain(`As of ${formatDate('2026-11-30')}`);
    expect(figures).toContain('more than one trading day old');
    const rate = el.querySelector('app-stale-note')?.textContent;
    expect(rate).toContain(`As of ${formatDate('2026-11-20')}`);
    expect(rate).toContain('more than a week old');
  });

  it('marks the figures partial with the count and the names (REQ-BOOKS-ST-2, REQ-UX-PAGE-10)', async () => {
    insightsBody = { ...INSIGHTS, unpriced: ['AAA.US', 'BBB.US'] };
    setup();
    await flushAll();
    expect(el.querySelector('app-left-out-note.partial-note')?.textContent).toContain(
      '2 holdings have no price and are left out: AAA.US, BBB.US.',
    );
  });

  it('holds every panel with a skeleton at the first render (REQ-BOOKS-ST-1)', async () => {
    setup();
    // Nothing has answered yet: this is the very first paint.
    expect(el.querySelectorAll('app-loading-state').length).toBeGreaterThanOrEqual(4);
    await flushAll();
    expect(el.querySelector('app-loading-state')).toBeNull();
  });

  it('keeps allocation, returns and history when slow panels fail (REQ-BOOKS-INS-12)', async () => {
    selected.set('pf_1');
    setup();
    const slow = ['/api/insights/agreement', '/api/insights/look-through', '/api/pnl'];
    const path = (r: TestRequest) => new URL(r.request.urlWithParams, 'http://x').pathname;
    const waiting: TestRequest[] = [];
    for (let i = 0; i < 6; i++) {
      for (const r of http.match(() => true))
        if (slow.includes(path(r))) waiting.push(r);
        else respond(r);
      await tick(5);
      fixture.detectChanges();
    }
    const others = () => {
      expect(el.querySelector('table.slices')).not.toBeNull();
      expect(el.textContent).toContain('Since the start');
      expect(el.querySelector('app-data-table')).not.toBeNull();
    };
    // Still loading: the other panels are already there.
    expect(waiting.map(path).sort()).toEqual([...slow].sort());
    others();
    for (const r of waiting)
      r.flush({ detail: 'database is busy' }, { status: 503, statusText: 'Unavailable' });
    await tick(5);
    fixture.detectChanges();
    others();
    // Each failed panel has its own Retry, which reads only that panel again.
    const failed = [...el.querySelectorAll<HTMLElement>('app-error-state')];
    expect(failed).toHaveLength(3);
    failed
      .find((f) => f.textContent?.includes('Could not load the corrected days'))!
      .querySelector('button')!
      .click();
    (await nextRequest(http, '/api/pnl')).flush(pnlBody);
    await tick(5);
    fixture.detectChanges();
    expect(el.querySelectorAll('app-error-state')).toHaveLength(2);
    expect(el.querySelector('app-value-change .statement')).not.toBeNull();
  });
});
