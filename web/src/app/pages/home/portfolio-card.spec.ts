import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { PnlSeries, PortfolioView, ReturnFigure, ScheduledJobView } from '../../api/models';
import type { PortfolioRef } from '../../api/portfolios.service';
import { TradingDayService } from '../../core/schedule/trading-day.service';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { formatDate } from '../../core/format/format';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import type { SubscriptionView } from '../../api/subscriptions.service';
import { HomeStore } from './home-store';
import { PortfolioCard, inRange, sessionLabel, splitMoney } from './portfolio-card';

const PORTFOLIO: PortfolioView = {
  data_as_of: null,
  mode: 'paper',
  live: false,
  taken_at: '2026-09-25T21:00:00Z',
  tick_id: 't2',
  currency: 'USD',
  cash: 1_000,
  positions: [],
  positions_value: 0,
  total_value: 1_000,
  snapshot_total_value: 1_000,
};

function figure(method: 'TWR' | 'MWR', value: number): ReturnFigure {
  return {
    method,
    value,
    start_day: '2026-06-01',
    end_day: '2026-09-25',
    annualized: false,
    label: `${method} 2026-06-01 to 2026-09-25`,
  };
}

function pnl(day: string): PnlSeries {
  return {
    strategy_id: null,
    rows: [
      {
        day,
        total_value: 1_000,
        daily_change: 25,
        daily_return: 0.025,
        cumulative_return: 0.025,
        drawdown: 0,
      },
    ],
  };
}

describe('sessionLabel (UX-34)', () => {
  const now = new Date('2026-09-28T15:00:00Z'); // a Monday

  it('says Today for today, the weekday for earlier this week, else Last session', () => {
    expect(sessionLabel('2026-09-28', now)).toBe('Today');
    expect(sessionLabel('2026-09-25', now)).toMatch(/Friday/);
    expect(sessionLabel('2026-09-10', now)).toBe('Last session');
    expect(sessionLabel(null, now)).toBe('Today');
  });
});

describe('overview helpers', () => {
  it('splits the cents off a money figure for the muted ink', () => {
    expect(splitMoney('$10,412.37')).toEqual(['$10,412', '.37']);
    expect(splitMoney('10.412,37 €')).toEqual(['10.412', ',37 €']);
    expect(splitMoney('•••••')).toEqual(['•••••', '']);
  });

  it('keeps the rows of the picked range', () => {
    const rows = ['2026-01-01', '2026-09-01', '2026-09-20', '2026-09-25'].map((day) => ({ day }));
    expect(inRange(rows, '1W').map((r) => r.day)).toEqual(['2026-09-20', '2026-09-25']);
    expect(inRange(rows, '1M')).toHaveLength(3);
    expect(inRange(rows, 'All')).toHaveLength(4);
  });
});

describe('PortfolioCard', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting(), HomeStore],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(
    books: PortfolioRef[],
    day = new Date().toISOString().slice(0, 10),
    extra: {
      portfolio?: Partial<PortfolioView>;
      pnl?: Partial<PnlSeries>;
      orders?: { status: string }[];
      follows?: Partial<SubscriptionView>[];
    } = {},
  ) {
    const fixture = TestBed.createComponent(PortfolioCard);
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios')).flush(page(books));
    if (books.length) {
      (await nextRequest(http, '/api/portfolio')).flush({ ...PORTFOLIO, ...extra.portfolio });
      (await nextRequest(http, '/api/pnl')).flush({ ...pnl(day), ...extra.pnl });
      (await nextRequest(http, '/api/orders')).flush(page(extra.orders ?? []));
    }
    (await nextRequest(http, '/api/subscriptions')).flush(page(extra.follows ?? []));
    for (let i = 0; i < 3; i++) {
      await tick(2);
      fixture.detectChanges();
    }
    return fixture.nativeElement as HTMLElement;
  }

  it('shows the value in the base currency and the returns without deposits', async () => {
    const el = await render(
      [book({ id: 'pf_1', name: 'Main', is_default: true, base_currency: 'EUR' })],
      undefined,
      {
        portfolio: { currency: 'USD', base_currency: 'EUR', total_value_base: 920 },
        pnl: { returns: [figure('TWR', 0.051), figure('MWR', 0.04)] },
      },
    );
    expect(el.textContent).toContain('Value in EUR: €920.00');
    // Under a year: both returns over their own days, never per year (NB-14).
    expect(el.querySelector('.returns')?.textContent).toContain(
      `${formatDate('2026-06-01')} to ${formatDate('2026-09-25')}: TWR +5.1%, MWR +4.0%. Deposits`,
    );
  });

  it('says annualized only when the API made the figure per year', async () => {
    const el = await render([book({ id: 'pf_1', name: 'Main', is_default: true })], undefined, {
      pnl: { returns: [figure('TWR', 0.051), { ...figure('MWR', 0.12), annualized: true }] },
    });
    expect(el.querySelector('.returns')?.textContent).toContain(
      'TWR +5.1%, MWR +12.0% annualized.',
    );
  });

  it('names the day of an old exchange rate (REQ-BOOKS-FX-9)', async () => {
    const el = await render(
      [book({ id: 'pf_1', name: 'Main', is_default: true, base_currency: 'EUR' })],
      undefined,
      { portfolio: { base_currency: 'EUR', total_value_base: 920, fx_stale_day: '2026-09-01' } },
    );
    expect(el.querySelector('app-stale-note')?.textContent).toContain(formatDate('2026-09-01'));
  });

  it('shows no base line when the base currency is the one shown', async () => {
    const el = await render([book({ id: 'pf_1', name: 'Main', is_default: true })]);
    expect(el.textContent).not.toContain('Value in');
    expect(el.querySelector('.returns')).toBeNull();
  });

  it('sets the figure in brass with a LIVE stamp only for a live portfolio', async () => {
    const el = await render([
      book({ id: 'pf_1', name: 'Real', is_default: true, trading: 'live' }),
    ]);
    expect(el.querySelector('.value')?.classList).toContain('brass');
    expect(el.querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
  });

  it('stays plain paper grey for a paper portfolio', async () => {
    const el = await render([book({ id: 'pf_1', name: 'Paper', is_default: true })]);
    expect(el.querySelector('.value')?.classList).not.toContain('brass');
    expect(el.querySelector('app-mode-stamp')?.textContent).toContain('PAPER');
  });

  it('stamps a read-only broker portfolio READ ONLY, never PAPER', async () => {
    const el = await render([
      book({ id: 'pf_1', name: 'DEGIRO', is_default: true, kind: 'broker', base_currency: 'EUR' }),
    ]);
    const stamp = el.querySelector('app-mode-stamp')?.textContent ?? '';
    expect(stamp).toContain('READ ONLY');
    expect(stamp).not.toContain('PAPER');
  });

  it('shows the value in the base currency when the book reports in it', async () => {
    const el = await render(
      [
        book({
          id: 'pf_1',
          name: 'DEGIRO',
          is_default: true,
          kind: 'broker',
          base_currency: 'EUR',
        }),
      ],
      undefined,
      {
        portfolio: {
          currency: 'EUR',
          base_currency: 'EUR',
          total_value: 1_000,
          total_value_base: 950,
        },
      },
    );
    const value = el.querySelector('.value')?.textContent ?? '';
    expect(value).toContain('€950.00');
    expect(value).not.toContain('$');
  });

  it('links Details to Insights', async () => {
    const el = await render([book({ id: 'pf_1', name: 'Paper', is_default: true })]);
    const details = [...el.querySelectorAll('a')].find((a) => a.textContent?.trim() === 'Details');
    expect(details?.getAttribute('href')).toBe('/insights');
  });

  it('labels a change from an earlier session with its weekday, not Today (UX-34)', async () => {
    const threeDaysAgo = new Date(Date.now() - 3 * 86_400_000).toISOString().slice(0, 10);
    const el = await render([book({ id: 'pf_1', name: 'Paper', is_default: true })], threeDaysAgo);
    const change = el.querySelector('.change')?.textContent ?? '';
    expect(change).toContain('+$25.00');
    expect(change).toContain('+2.50%');
    expect(change).not.toContain('today');
    expect(el.querySelector('app-as-of .stale')).toBeNull(); // not marked unless the API says so
    expect(change).toMatch(/on \w+day/);
  });

  it('marks the figure stale when its prices are over a trading day old (REQ-PORT-PNL-13)', async () => {
    const books = [book({ id: 'pf_1', name: 'Paper', is_default: true })];
    const old = await render(books, '2026-12-01', { pnl: { stale: true, as_of: '2026-12-01' } });
    const marker = old.querySelector('app-as-of .stale');
    expect(marker?.textContent).toContain('As of');
    // Why, in a sentence, for every role (REQ-UX-STATE-2).
    expect(marker?.textContent).toContain('No newer prices have come in since.');
  });

  it('dates the value by a position with no newer price (REQ-DATA-LOSS-4)', async () => {
    const day = {
      day: '2026-12-10',
      previous_day: '2026-12-09',
      value: 1000,
      change: 1,
      change_pct: 0.001,
      stale: true,
      prices_from: '2026-12-01',
    };
    const el = await render([book({ id: 'pf_1', name: 'Paper', is_default: true })], undefined, {
      portfolio: { data_as_of: '2026-12-10' },
      pnl: { stale: true, as_of: '2026-12-01', day_change: day },
    });
    const lines = [...el.querySelectorAll('app-as-of')].map((l) => l.textContent ?? '');
    expect(lines).toHaveLength(1);
    expect(lines[0]).toContain(formatDate('2026-12-01'));
    expect(el.querySelectorAll('app-as-of .stale')).toHaveLength(1);
  });

  it('dates the value by its prices and an old change by its own day (REQ-UX-RESIL-6)', async () => {
    const today = new Date().toISOString().slice(0, 10);
    const el = await render([book({ id: 'pf_1', name: 'Paper', is_default: true })], undefined, {
      portfolio: { data_as_of: today },
      pnl: { stale: true, as_of: '2026-12-01' },
    });
    const lines = [...el.querySelectorAll('app-as-of')].map((l) => l.textContent ?? '');
    expect(lines).toHaveLength(2);
    expect(lines[0]).toContain(formatDate(today));
    expect(el.querySelectorAll('app-as-of .stale')).toHaveLength(1);
    expect(lines[1]).toContain(formatDate('2026-12-01'));
    expect(lines[1]).toContain('wait for the next trading run');
  });

  it('says No P&L yet with the first trading run, never a zero (REQ-PORT-PNL-17)', async () => {
    const day = TestBed.inject(TradingDayService);
    day['jobsSignal'].set([
      { name: 'tick', action: 'tick', next_run_at: new Date(Date.now() + 3_600_000).toISOString() },
    ] as ScheduledJobView[]);
    const el = await render(
      [book({ id: 'pf_1', name: 'Paper', is_default: true, initial_cash: 2500 })],
      undefined,
      {
        portfolio: {
          taken_at: null,
          positions: [],
          positions_value: 0,
          cash: 2500,
          total_value: 2500,
        },
        pnl: { rows: [], day_change: null },
      },
    );
    expect(el.querySelector('.no-pnl')?.textContent).toContain('No P&L yet');
    expect(el.querySelector('.no-pnl')?.textContent).toMatch(/first trading run, on .+ at \d/);
    const facts = [...el.querySelectorAll('.fact-list dt')].map((d) => d.textContent);
    expect(facts).toEqual(['Cash']);
    expect(el.textContent).not.toMatch(/(^|[^\d,.])0(\.00)?%/);
    expect(el.textContent).not.toContain('$0.00');
    expect(el.textContent).not.toContain('Could not load');
  });

  it('with no portfolio offers to open one and hides Details (UX-13)', async () => {
    const el = await render([]);
    const links = [...el.querySelectorAll('a')];
    expect(links.map((a) => a.textContent?.trim())).toEqual(['Open a paper portfolio']);
    expect(links[0].getAttribute('href')).toBe('/welcome?step=portfolio');
    expect(el.textContent).not.toMatch(/admin/i);
    http.expectNone('/api/portfolio');
  });

  it('offers a viewer no portfolio to open (flow 1)', async () => {
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush({
      ...TRADER,
      role: 'viewer',
      scopes: ['read'],
    });
    await loading;
    const el = await render([]);
    expect(el.querySelectorAll('a')).toHaveLength(0);
    expect(el.textContent).not.toContain('Open a paper portfolio');
    expect(el.textContent).toContain('No portfolio');
  });

  it('offers a self-service viewer a paper portfolio (open sign-up)', async () => {
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush({
      ...TRADER,
      role: 'viewer',
      scopes: ['read', 'paper'],
    });
    await loading;
    const el = await render([]);
    expect(el.textContent).not.toContain('you do not hold a portfolio');
    const links = [...el.querySelectorAll('a')].map((a) => a.textContent?.trim());
    expect(links).toContain('Open a paper portfolio');
  });

  it('lists cash, invested, open orders and the worst drop beside the figure', async () => {
    const rows = [
      { ...pnl('2026-09-24').rows[0], drawdown: -0.02 },
      { ...pnl('2026-09-25').rows[0], drawdown: -0.01 },
    ];
    const el = await render([book({ id: 'pf_1', name: 'Paper', is_default: true })], undefined, {
      portfolio: { cash: 3_108.52, positions_value: 7_303.85 },
      // the worst day may be older than the rows the first screen gets
      pnl: { rows, max_drawdown: -0.0231 },
      orders: [{ status: 'submitted' }, { status: 'filled' }, { status: 'pending' }],
    });
    const facts = [...el.querySelectorAll('.fact-list > div')].map((d) => [
      d.querySelector('dt')?.textContent?.trim(),
      d.querySelector('dd')?.textContent?.trim(),
    ]);
    expect(facts).toEqual([
      ['Cash', '$3,108.52'],
      ['Invested', '$7,303.85'],
      ['Open orders', '2'],
      ['Worst drop', '-2.31%'],
    ]);
    expect(el.querySelector('.fact-list dd.loss')?.textContent).toContain('-2.31%');
  });

  it('draws the value curve with a range picker once there are two days', async () => {
    const rows = [pnl('2026-09-24').rows[0], { ...pnl('2026-09-25').rows[0], total_value: 1_100 }];
    const el = await render([book({ id: 'pf_1', name: 'Paper', is_default: true })], undefined, {
      pnl: { rows },
    });
    expect(el.querySelector('app-equity-area [role="img"]')?.getAttribute('aria-label')).toBe(
      'Portfolio value over 1M: from $1,000.00 to $1,100.00.',
    );
    const ranges = [...el.querySelectorAll('.range [role="radio"]')].map((b) =>
      b.textContent?.trim(),
    );
    expect(ranges).toEqual(['1W', '1M', '3M', '1Y', 'All']);
  });

  it('reads the older days only when a longer range is picked', async () => {
    const day = (d: string, total_value: number) => ({ ...pnl(d).rows[0], total_value });
    const recent = [day('2026-09-24', 1_000), day('2026-09-25', 1_100)];
    const el = await render([book({ id: 'pf_1', name: 'Paper', is_default: true })], undefined, {
      pnl: { rows: recent, first_day: '2025-01-02' },
    });
    const pick = (label: string) =>
      [...el.querySelectorAll<HTMLElement>('.range [role="radio"]')]
        .find((b) => b.textContent?.trim() === label)!
        .click();
    const settle = async () => {
      for (let i = 0; i < 3; i++) {
        TestBed.tick();
        await tick(2);
      }
    };
    pick('3M');
    await settle();
    http.expectNone((r) => r.url.startsWith('/api/pnl'));

    pick('All');
    await settle();
    // never three months drawn under "All"
    expect(el.querySelector('app-equity-area')).toBeNull();
    expect(el.querySelector('.curve-wait app-loading-state')).not.toBeNull();
    const asked = await nextRequest(http, '/api/pnl');
    expect(asked.request.urlWithParams).not.toContain('view=');
    asked.flush({ ...pnl('2026-09-25'), rows: [day('2025-01-02', 500), ...recent] });
    await settle();
    expect(el.querySelector('app-equity-area [role="img"]')?.getAttribute('aria-label')).toBe(
      'Portfolio value over all time: from $500.00 to $1,100.00.',
    );
  });

  it('says so when the older days do not load', async () => {
    const el = await render([book({ id: 'pf_1', name: 'Paper', is_default: true })], undefined, {
      pnl: {
        rows: [pnl('2026-09-24').rows[0], pnl('2026-09-25').rows[0]],
        first_day: '2025-01-02',
      },
    });
    [...el.querySelectorAll<HTMLElement>('.range [role="radio"]')].at(-1)!.click();
    TestBed.tick();
    (await nextRequest(http, '/api/pnl')).flush(null, { status: 503, statusText: 'busy' });
    await tick(2);
    TestBed.tick();
    expect(el.querySelector('.curve-wait')?.textContent).toContain('Could not load the older days');
    expect(el.querySelector('app-equity-area')).toBeNull();
  });

  it('counts paper days toward a broker account on the meter', async () => {
    const el = await render([book({ id: 'pf_1', name: 'Paper', is_default: true })], undefined, {
      follows: [
        { id: 's1', portfolio_id: 'pf_1', paper_days_completed: 6, paper_days_required: 20 },
        { id: 's2', portfolio_id: 'pf_1', paper_days_completed: 2, paper_days_required: 20 },
      ],
    });
    expect(el.querySelector('.meter-head')?.textContent).toContain('6 of 20');
    expect(el.querySelectorAll('.ticks li')).toHaveLength(20);
    expect(el.querySelectorAll('.ticks li.on')).toHaveLength(6);
    expect(el.querySelector('.meter-text')?.textContent).toContain('After 20 paper days');
    // In the vocabulary's words, once, with the way to real money (F41, F102).
    expect(el.querySelector('.meter-head')?.textContent).toContain('Your paper days');
    expect(el.querySelector('.meter-text a')?.getAttribute('href')).toBe('/going-live');
  });
});
