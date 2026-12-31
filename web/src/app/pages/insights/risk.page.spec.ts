import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import { tick } from '../../../testing/http';
import { INSIGHTS, LIVE, POLICY, RISK_HISTORY } from './insights.fixtures';
import { RiskPage, violationText } from './risk.page';

const NO_GREEKS = {
  mode: 'paper',
  live: false,
  portfolio_id: 'pf_2',
  base_currency: 'USD',
  as_of: null,
  option_positions: 0,
  oldest_quote: null,
  dollar_delta: 0,
  dollar_gamma: 0,
  vega: 0,
  theta: 0,
  by_underlying: [],
  unknown: [],
};

describe('RiskPage', () => {
  let fixture: ComponentFixture<RiskPage>;
  let http: HttpTestingController;
  let chart: FakeChartEngine;
  let el: HTMLElement;
  let live: typeof LIVE;
  let insights: typeof INSIGHTS;
  let mine: Record<string, number>;
  let policy: typeof POLICY;
  const selected = signal<string | null>('pf_2');
  const seen: string[] = [];

  const canManage = signal(true);

  beforeEach(() => {
    canManage.set(true);
    live = LIVE;
    insights = INSIGHTS;
    mine = {};
    policy = POLICY;
    seen.length = 0;
    chart = new FakeChartEngine();
    TestBed.configureTestingModule({
      imports: [RiskPage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideFakeChart(chart),
        {
          provide: SessionService,
          useValue: { can: () => canManage(), whyNot: () => null, csrfToken: () => null },
        },
        {
          provide: PortfolioContextService,
          useValue: {
            selectedId: selected,
            settled: () => true,
            live: signal(false),
            current: () => ({
              id: 'pf_1',
              name: 'Main',
              kind: 'simulated',
              trading: 'paper',
              base_currency: 'USD',
            }),
            state: () => 'ready',
            noBook: () => false,
            query: () => (selected() ? { portfolio_id: selected() } : {}),
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(RiskPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => http.verify());

  function respond(req: TestRequest): void {
    const url = new URL(req.request.urlWithParams, 'http://localhost');
    seen.push(url.pathname + url.search);
    switch (url.pathname) {
      case '/api/risk/live':
        return req.flush(live);
      case '/api/insights':
        return req.flush(insights);
      case '/api/risk/policy':
        return req.flush(policy);
      case '/api/risk/limits':
        return req.flush({
          system: policy,
          mine,
          effective: { ...policy, ...mine },
          ignored: [],
        });
      case '/api/risk/greeks':
        return req.flush(NO_GREEKS);
      case '/api/risk/snapshots':
        return req.flush(RISK_HISTORY);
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

  it('leaves "why did a ticker trade" to trading runs and orders (F68)', async () => {
    await flushAll();
    expect(el.querySelector('app-why-not-panel')).toBeNull();
    // BOOKS-X-1: the portfolio's PAPER or LIVE stamp sits next to the title.
    expect(el.querySelector('app-page-header .title-row app-book-stamp')).not.toBeNull();
  });

  it('shows each measure against its limit, with the status in words', async () => {
    await flushAll();
    const limits = el.querySelector('.limits')!;
    const text = limits.textContent ?? '';
    expect(text).toContain('Largest holding');
    expect(text).toContain('of 50.0%');
    expect(text).toContain('Near the limit');
    expect(text).toContain('Over the limit');
    expect(text).toContain('Weight in crypto');
    expect(text).not.toContain('No limit set');
    expect(text).not.toContain('VaR misses');
    expect(limits.querySelectorAll('.limit-over').length).toBeGreaterThan(0);
    // F19: the limits that apply lead, then your own, then what is not limited.
    const text2 = el.textContent ?? '';
    expect(text2).toContain('System limits apply:');
    expect(text2.indexOf('System limits apply:')).toBeLessThan(
      text2.indexOf('Not limited by the system: sector'),
    );
    expect(text2).toContain('You have set none of your own.');
    const link = [...el.querySelectorAll('a')].find((a) => a.textContent?.includes('stricter'));
    expect(link?.getAttribute('href')).toBe('/going-live#limits');
  });

  it('says a limit has no reading, never that it is clear', async () => {
    policy = { ...POLICY, max_weight_per_ticker: 0.9, max_weight_per_asset_class: {} };
    insights = {
      ...INSIGHTS,
      risk: {
        ...INSIGHTS.risk,
        history: null,
        flow_fx_missing: 'CHF',
        holdings: { ...INSIGHTS.risk.holdings!, volatility: 0.1 },
      },
    };
    const lead = () => el.querySelector('app-page-header')?.textContent ?? '';
    expect(lead()).not.toContain('limits are clear');
    await flushAll();
    const rows = [...el.querySelectorAll<HTMLElement>('.limits li')];
    const drawdown = rows.find((r) => r.textContent?.includes('Drawdown from the peak'))!;
    expect(drawdown.querySelector('.limit-status')?.textContent).toBe('No reading');
    expect(lead()).toContain(`1 of ${rows.length} limits has no reading.`);
    expect(el.querySelector('app-left-out-note')?.textContent).toContain(
      'until an exchange rate for a CHF deposit or withdrawal is loaded.',
    );
    expect(lead()).not.toContain('limits are clear');
  });

  it('says which holdings the readings leave out (REQ-BOOKS-ST-2)', async () => {
    policy = { ...POLICY, max_weight_per_ticker: 0.9, max_weight_per_asset_class: {}, rules: {} };
    insights = {
      ...INSIGHTS,
      currency: 'EUR',
      unpriced: ['AAA.US', 'BBB.US'],
      unconverted: ['7203.TSE'],
    };
    await flushAll();
    expect(el.querySelector('.limits')?.textContent).toContain('Within limit');
    expect(el.querySelector('app-page-header')?.textContent).not.toContain('limits are clear');
    const partial = [...el.querySelectorAll('app-left-out-note')].map((n) => n.textContent);
    expect(partial).toHaveLength(2);
    expect(partial[0]).toContain('2 holdings have no price and are left out: AAA.US, BBB.US.');
    expect(partial[1]).toContain(
      '1 holding has no exchange rate to EUR and is left out: 7203.TSE.',
    );
  });

  it('shows no empty list when no limit is set, only the one line (PB-02)', async () => {
    policy = {
      ...POLICY,
      max_weight_per_ticker: 1,
      max_open_positions: null,
      max_weight_per_asset_class: {},
      rules: {},
    } as unknown as typeof POLICY;
    await flushAll();
    expect(el.querySelector('.limits')).toBeNull();
    expect(el.textContent).not.toContain('System limits apply:');
    expect(el.textContent).toContain('Not limited by the system: the largest holding');
  });

  it('keeps the strategy table short enough to fit', async () => {
    await flushAll();
    expect(el.textContent).not.toContain('Violation ratio');
  });

  it("shows today's VaR and ES and how often the model missed", async () => {
    await flushAll();
    const text = el.textContent ?? '';
    expect(text).toContain('Likely worst day (1 in 20)');
    expect(text).toContain('Average of the worst days');
    expect(text).toContain('Could lose 2.0%');
    expect(text).toContain('Could lose 2.5%');
    expect(text).not.toContain('VaR 99%');
    expect(text).toContain('3 days were worse than expected (about 1 in 20 is normal).');
    expect(text).not.toContain('times the expected rate');
    expect(text).not.toContain('Treat these numbers with care');
  });

  it("shows money in the book's currency", async () => {
    insights = { ...INSIGHTS, currency: 'EUR' };
    await flushAll();
    const text = el.textContent ?? '';
    expect(text).toContain('€');
    expect(text).not.toContain('$');
  });

  it('warns when the model is out of band, and shows a fading sleeve', async () => {
    live = {
      ...LIVE,
      portfolio: { ...LIVE.portfolio!, ratio_out_of_band: true, violation_ratio_95: 2.4 },
    };
    await flushAll();
    expect(el.textContent).toContain('Treat these numbers with care');
    expect(el.textContent).toContain('Fading');
    // the reason is a sentence: it sits in the row's detail, not the cell
    const fading = [...el.querySelectorAll('td')].find((td) => td.textContent?.includes('Fading'));
    const toggle = fading?.closest('tr')?.querySelector<HTMLButtonElement>('button[aria-expanded]');
    toggle!.click();
    fixture.detectChanges();
    expect(el.textContent).toContain('live IR 0.1 is under half the backtest IR 0.9');
  });

  it('draws the history and pages the readings for the picked portfolio', async () => {
    await flushAll();
    const series = chart.last!;
    expect(series.map((s) => s.id)).toEqual(['var95', 'es95', 'loss']);
    expect(series[0].points[0].time).toBe('2026-09-24');
    expect(el.textContent).toContain('2 days');
    const snapshotCalls = seen.filter((u) => u.startsWith('/api/risk/snapshots'));
    expect(snapshotCalls.some((u) => u.includes('limit=200'))).toBe(true);
    expect(snapshotCalls.some((u) => u.includes('limit=20&') || u.endsWith('limit=20'))).toBe(true);
    expect(snapshotCalls.every((u) => u.includes('portfolio_id=pf_2'))).toBe(true);
  });

  it('asks for a first trading run when there are no readings', async () => {
    live = { ...LIVE, portfolio: null, strategies: [], as_of: null };
    await flushAll();
    expect(el.textContent).toContain('No risk readings yet');
    expect(el.textContent).toContain('No strategy parts yet');
  });

  it('shows your own stricter limits in the rows and says so (area 5)', async () => {
    mine = { max_weight_per_ticker: 0.2, min_order_notional: 250 };
    await flushAll();
    const rows = [...el.querySelectorAll<HTMLElement>('.limits li')];
    const largest = rows.find((r) => r.textContent?.includes('Largest holding'))!;
    expect(largest.textContent).toContain('of 20.0%');
    expect(largest.querySelector('.yours')?.textContent).toContain('Your limit');
    const positions = rows.find((r) => r.textContent?.includes('Open positions'))!;
    expect(positions.querySelector('.yours')).toBeNull();
    expect(el.querySelector('.limits + .mine')?.textContent).toContain('Rows marked Your limit');
    expect(el.querySelector('.mine + .hint')?.textContent).toContain(
      'Buys worth less than $250.00 are skipped',
    );
    // Your own limits live on Going live now (F3).
    expect(el.querySelector('a[href="/going-live#limits"]')?.textContent).toContain(
      'Change your limits',
    );
  });

  it('names each strategy part in words, not by id', async () => {
    await flushAll();
    expect(el.textContent).toContain("Each strategy's part");
    expect(el.textContent).not.toContain('Strategy sleeves');
  });

  it('says plainly when no day beat the model', async () => {
    await flushAll();
    expect(violationText(0, null, null)).toBe(
      'No day was worse than expected (about 1 in 20 is normal).',
    );
    expect(violationText(1, null, null)).toBe(
      '1 day was worse than expected (about 1 in 20 is normal).',
    );
  });

  it('never shows a raw p-value, and says plainly when misses beat chance (UX-69)', async () => {
    await flushAll();
    expect(el.textContent).not.toMatch(/\(p \d/);
    expect(violationText(3, 1.2, 0.61)).toBe(
      '3 days were worse than expected (about 1 in 20 is normal).',
    );
    expect(violationText(9, 3, 0.01)).toBe(
      '9 days were worse than expected (about 1 in 20 is normal). That is more often than chance explains.',
    );
  });

  it('offers a viewer no link to change limits (REQ-BOOKS-ROLE-2)', async () => {
    canManage.set(false);
    await flushAll();
    expect(el.textContent).toContain('You have set none of your own.');
    expect(el.querySelector('a[href^="/going-live"]')).toBeNull();
  });

  it('says when an old exchange rate is behind the readings (REQ-BOOKS-ST-3)', async () => {
    insights = { ...INSIGHTS, stale_day: null, fx_stale_day: '2026-11-20' };
    await flushAll();
    const note = el.querySelector('app-stale-note')?.textContent;
    expect(note).toContain('An exchange rate behind these figures was more than a week old');
  });

  it('dates old readings and retries one failed panel (REQ-BOOKS-ST-3, REQ-BOOKS-X-5)', async () => {
    insights = { ...INSIGHTS, stale_day: '2026-11-30' };
    const path = (r: TestRequest) => new URL(r.request.urlWithParams, 'http://x').pathname;
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    for (let i = 0; i < 6; i++) {
      for (const r of http.match(() => true))
        if (path(r) === '/api/risk/limits')
          r.flush({ detail: 'busy' }, { status: 503, statusText: 'Unavailable' });
        else respond(r);
      await tick(5);
      fixture.detectChanges();
    }
    expect(el.querySelector('app-stale-note')?.textContent).toContain('As of');
    const failed = el.querySelectorAll<HTMLElement>('app-error-state');
    expect(failed).toHaveLength(1);
    expect(failed[0].textContent).toContain('Your own limits could not load');
    seen.length = 0;
    failed[0].querySelector('button')!.click();
    await flushAll();
    expect(seen).toHaveLength(1);
    expect(seen[0]).toContain('/api/risk/limits');
    expect(el.querySelector('app-error-state')).toBeNull();
  });
});
