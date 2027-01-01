import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, input, output, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type {
  BrokerInfo,
  GoLiveReport,
  OrderView,
  PnlRowView,
  StatusChangeView,
  StrategyDetail,
  StrategyFigures,
  TearSheetView,
} from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { actorWords } from '../../shared/actor-name';
import { ToastService } from '../../core/notify/toast.service';
import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import { CATALOGUE, dipFlow } from '../../../testing/block-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import {
  answerDialog,
  dialogForm,
  fillDialog,
  goLiveReport,
  isHoldDialog,
} from '../../../testing/status-dialog';
import { QUIT_RULE, STRATEGY_METADATA, figures, paper } from '../../../testing/strategy-fixtures';
import { LIFECYCLE } from '../../shared/governance-labels';
import { WhyNotPanel } from '../../shared/ui/why-not-panel';
import { LiveRecordCard } from '../going-live/live-record-card';
import { FollowPanel } from './follow-panel';
import { actorName } from './strategy-format';
import {
  StrategyDetailPage,
  asTab,
  autoDemoteWords,
  detailActions,
  historyEntries,
  paperPerformance,
  quitLimitWords,
  statusActions,
  tierWords,
} from './strategy-detail.page';

/** The follow panel has its own spec; here only where it shows matters. */
@Component({ selector: 'app-follow-panel', template: 'Follow panel' })
class FollowPanelStub {
  readonly strategyId = input.required<string>();
  readonly strategyName = input<string | null>(null);
  readonly author = input<string | null>(null);
  readonly status = input<string | null>(null);
  readonly trialDaysNeeded = input<number | null>(null);
  readonly changed = output<void>();
}

/** The record card has its own spec; here only which records show. */
@Component({ selector: 'app-live-record-card', template: 'Record' })
class LiveRecordCardStub {
  readonly portfolioId = input.required<string>();
  readonly bookName = input<string | null>(null);
}

/** The why-not panel has its own spec. */
@Component({ selector: 'app-why-not-panel', template: 'Why not' })
class WhyNotPanelStub {
  readonly strategyId = input<string | null>(null);
}

const DETAIL: StrategyDetail = {
  id: 'momentum-v3',
  status: 'shadow',
  class_path: 'stonks.strategies.momentum.MomentumStrategy',
  applicable_asset_classes: ['equity', 'crypto'],
  params: { lookback: 126, top_n: 5, universe: ['AAPL.US', 'MSFT.US'] },
  created_at: '2026-09-01T10:00:00Z',
  updated_at: '2026-09-20T10:00:00Z',
  metadata: STRATEGY_METADATA,
  status_history: [],
  can_manage: true,
  quit_rule: QUIT_RULE,
  survival_reports: [
    { test_id: 'oos', passed: true, notes: 'held up out of sample', metrics: { cagr_oos: 0.1234 } },
    { test_id: 'drift', passed: false, notes: '', metrics: { drift: 0.31, limit: null } },
  ],
};

const HISTORY: StatusChangeView[] = [
  {
    id: 1,
    kind: 'status',
    from_status: null,
    to_status: 'shadow',
    actor: 'service:system',
    reason: 'registered by lab run',
    override: false,
    golive_passed: null,
    golive_report: null,
    created_at: '2026-09-01T10:00:00Z',
  },
  {
    id: 2,
    kind: 'status',
    from_status: 'shadow',
    to_status: 'active',
    actor: 'api',
    reason: 'paper period looked fine but was short',
    override: true,
    golive_passed: false,
    golive_report: null,
    created_at: '2026-09-10T10:00:00Z',
  },
];

const PNL: PnlRowView[] = [
  {
    day: '2026-09-01',
    total_value: 10000,
    cumulative_return: 0,
    drawdown: 0,
    daily_change: null,
    daily_return: null,
    days_elapsed: 0,
  },
  {
    day: '2026-09-02',
    total_value: 9500,
    cumulative_return: -0.05,
    drawdown: -0.05,
    daily_change: -500,
    daily_return: -0.05,
    days_elapsed: 1,
  },
  {
    day: '2026-09-22',
    total_value: 10800,
    cumulative_return: 0.08,
    drawdown: 0,
    daily_change: 100,
    daily_return: 0.01,
    days_elapsed: 21,
  },
];

const ORDER: OrderView = {
  mode: 'paper',
  live: false,
  client_id: 'c1',
  tick_id: 't1',
  strategy_id: 'momentum-v3',
  strategy_name: null,
  ticker: 'AAPL.US',
  side: 'buy',
  quantity: 12,
  order_type: 'market',
  limit_price: null,
  status: 'filled',
  status_reason: null,
  broker_order_id: null,
  created_at: '2026-09-20T14:00:00Z',
  updated_at: '2026-09-20T14:00:00Z',
};

const SIMULATED: BrokerInfo = {
  kind: 'simulated',
  paper: true,
  allow_live: false,
  credentials_configured: false,
  real_money_books: 0,
  trades_real_money: false,
};
const REAL: BrokerInfo = {
  kind: 'alpaca',
  paper: false,
  allow_live: true,
  credentials_configured: true,
  real_money_books: 0,
  trades_real_money: true,
};

const page = <T>(items: T[]) => ({ items, total: items.length, limit: 10, offset: 0 });

function sheetFor(
  detail: StrategyDetail,
  opts: { golive?: GoLiveReport | null; curve?: PnlRowView[]; figures?: StrategyFigures } = {},
): TearSheetView {
  const curve = opts.curve ?? PNL;
  return {
    strategy: detail,
    paper: paper({
      // The server counts one day per row (leaderboard.paper_figures).
      days: curve.length,
      total_return: curve.length ? 0.08 : null,
      max_drawdown: curve.length ? -0.05 : null,
      trades: 2,
    }),
    figures:
      opts.figures ??
      figures({
        days: curve.length,
        first_day: curve[0]?.day ?? null,
        as_of: curve.at(-1)?.day ?? null,
      }),
    curve,
    monthly_returns: [],
    recent_trades: [],
    book_trades: 0,
    live_since: null,
    golive:
      opts.golive !== undefined
        ? opts.golive
        : detail.status === 'retired'
          ? null
          : goLiveReport(detail.id, false),
    status_history: [],
  };
}

describe('historyEntries', () => {
  it('says You for your own change (REQ-UX-AUDIT-1)', () => {
    const mine = [{ ...HISTORY[0], actor: 'user:usr_1', actor_name: 'Ann' }];
    expect(historyEntries(mine, 'usr_1')[0].actor).toBe('You');
    expect(historyEntries(mine, 'usr_2')[0].actor).toBe('Ann');
  });
});

describe('StrategyDetailPage', () => {
  let fixture: ComponentFixture<StrategyDetailPage>;
  let controller: HttpTestingController;
  let toasts: ToastService;
  let el: HTMLElement;
  let chart: FakeChartEngine;
  const allowed = signal(true);

  beforeEach(async () => {
    allowed.set(true);
    chart = new FakeChartEngine();
    TestBed.configureTestingModule({
      imports: [StrategyDetailPage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideFakeChart(chart),
      ],
    });
    TestBed.overrideComponent(StrategyDetailPage, {
      remove: { imports: [FollowPanel, WhyNotPanel, LiveRecordCard] },
      add: { imports: [FollowPanelStub, WhyNotPanelStub, LiveRecordCardStub] },
    });
    // The Rules tab loads on demand.
    await TestBed.compileComponents();
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockImplementation(() => allowed());
    vi.spyOn(session, 'whyNot').mockImplementation(() => (allowed() ? null : 'Admins only.'));
    controller = TestBed.inject(HttpTestingController);
    toasts = TestBed.inject(ToastService);
    fixture = TestBed.createComponent(StrategyDetailPage);
    fixture.componentRef.setInput('id', 'momentum-v3');
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => {
    // The last retrain, looked up for a reload.
    controller.match((r) => r.url.startsWith('/api/jobs?')).forEach((r) => r.flush(page([])));
    controller.verify();
  });

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(5);
      fixture.detectChanges();
    }
  }

  /** Flush the page's reads: the strategy, its history, its trial record and orders. */
  async function load(
    detail = DETAIL,
    history = HISTORY,
    opts: {
      passed?: boolean;
      golive?: GoLiveReport | null;
      curve?: PnlRowView[];
      orders?: OrderView[];
      broker?: BrokerInfo;
      figures?: StrategyFigures;
    } = {},
  ): Promise<void> {
    (await nextRequest(controller, '/api/strategies/momentum-v3')).flush(detail);
    (await nextRequest(controller, '/api/strategies/momentum-v3/history')).flush(page(history));
    (await nextRequest(controller, '/api/strategies/momentum-v3/tearsheet')).flush(
      sheetFor(detail, {
        golive:
          opts.golive !== undefined
            ? opts.golive
            : opts.passed !== undefined
              ? goLiveReport(detail.id, opts.passed)
              : undefined,
        curve: opts.curve,
        figures: opts.figures,
      }),
    );
    (await nextRequest(controller, '/api/orders')).flush(page(opts.orders ?? []));
    await settle();
    if (detail.status === 'active') {
      (await nextRequest(controller, '/api/brokers')).flush(opts.broker ?? SIMULATED);
      await settle();
    }
  }

  async function reloaded(status: StrategyDetail['status']): Promise<void> {
    const detail = { ...DETAIL, status };
    (await nextRequest(controller, '/api/strategies/momentum-v3')).flush(detail);
    (await nextRequest(controller, '/api/strategies/momentum-v3/history')).flush(page(HISTORY));
    (await nextRequest(controller, '/api/strategies/momentum-v3/tearsheet')).flush(
      sheetFor(detail, { golive: status === 'retired' ? null : goLiveReport(detail.id, true) }),
    );
    await settle();
    if (status === 'active') {
      (await nextRequest(controller, '/api/brokers')).flush(SIMULATED);
      await settle();
    }
  }

  /** The reads behind the real-money records: your follows and portfolios. */
  async function recordReads(follows: unknown[], books: unknown[]): Promise<void> {
    (await nextRequest(controller, '/api/subscriptions')).flush(page(follows));
    (await nextRequest(controller, '/api/portfolios')).flush(page(books));
    await settle();
  }

  /** The reads behind the approval ticket: check, broker and followers. */
  async function ticketReads(passed: boolean, broker: BrokerInfo = SIMULATED): Promise<void> {
    (await nextRequest(controller, '/api/strategies/momentum-v3/golive')).flush(
      goLiveReport('momentum-v3', passed),
    );
    (await nextRequest(controller, '/api/brokers')).flush(broker);
    (await nextRequest(controller, '/api/subscriptions')).flush(page([]));
    await settle();
  }

  function button(label: string, scope = 'app-page-header'): HTMLButtonElement | undefined {
    return Array.from(el.querySelectorAll<HTMLButtonElement>(`${scope} button`)).find(
      (b) => b.textContent?.trim() === label,
    );
  }

  async function openTab(label: string): Promise<void> {
    Array.from(el.querySelectorAll<HTMLButtonElement>('app-page-tabs button'))
      .find((b) => b.textContent?.trim() === label)!
      .click();
    await settle();
    // the Results tab asks which of your portfolios trade it
    if (label === 'Results') await recordReads([], []);
  }

  it('shows a viewer everything but the link to test it again (REQ-STRAT-UI-8)', async () => {
    const again = () => el.querySelector('app-page-header a[href^="/lab"], a[href^="/studio"]');
    await load();
    expect(again()).not.toBeNull();
    allowed.set(false);
    fixture.detectChanges();
    expect(again()).toBeNull();
    expect(el.querySelector('h1')?.textContent).toBeTruthy();
  });

  it('opens on a plain verdict, with one line on the checks (F33, F12)', async () => {
    await load(DETAIL, HISTORY, { passed: false });
    const verdict = el.querySelector('app-strategy-verdict')!;
    // On trial is information, not a warning (R03).
    expect(verdict.textContent).toContain('On trial');
    expect(verdict.textContent).toMatch(/On trial: 3 of 20 days\. Approval comes after the/);
    // No coloured box and no list of every check here: one line and a way to all of them.
    expect(el.querySelector('.verdict-panel.callout')).toBeNull();
    expect(el.querySelector('.verdict-checks')).toBeNull();
    const line = el.querySelector('.check-line')!;
    expect(line.textContent!.replace(/\s+/g, ' ')).toContain('0 of 1 approval checks pass.');
    line.querySelector('button')!.click();
    await settle();
    expect(el.querySelector('app-golive-check-list')).not.toBeNull();
  });

  it('shows the trial result from its test book with a value chart', async () => {
    await load();
    const perf = el.querySelector('.summary-strip')!.textContent!.replace(/\s+/g, ' ');
    expect(perf).toContain('+8.00%');
    expect(perf).toContain('-5.00%');
    // Days on trial from the rows, the same count as the verdict (NB-13).
    expect(perf).toContain('Days on trial 3');
    expect(el.querySelector('#perf-title')!.textContent).toBe('Trial results');
    const summary = el.querySelector('app-time-series-chart')!.textContent!;
    expect(summary).toContain('a return of +8.00%');
    await settle();
    expect(chart.last?.map((s) => s.id)).toEqual(['value', 'drawdown']);
    expect(chart.last?.[0].points).toHaveLength(3);
  });

  it('says the day count instead of the return and Sharpe while it is too early (REQ-STRAT-STATE-4)', async () => {
    await load(DETAIL, HISTORY, { figures: figures({ days: 3, too_early: true }) });
    const strip = () => el.querySelector('.summary-strip')!.textContent!;
    expect(strip()).toContain('Day 3 of at least 63');
    const overview = el.cloneNode(true) as HTMLElement;
    expect(overview.textContent).not.toContain('8.00%');
    await openTab('Results');
    const tiles = [...el.querySelectorAll('.tiles app-stat-tile')].map((x) => x.textContent ?? '');
    expect(tiles.filter((x) => x.includes('Day 3 of at least 63'))).toHaveLength(2);
    expect(el.textContent).not.toContain('8.00%');
  });

  it('labels its figures with source, period and why they are old (REQ-STRAT-STATE-5)', async () => {
    await load(DETAIL, HISTORY, {
      figures: figures({ stale: true, stale_reason: 'data_missing' }),
    });
    const note = el.querySelector('app-figures-note.figures-note')!.textContent!;
    expect(note).toMatch(/Paper, .* to .*/);
    expect(note).toContain('Stale: prices missing');
  });

  it('warns when the company figures it reads stopped updating (REQ-DATA-LOSS-7)', async () => {
    await load({
      ...DETAIL,
      data_updates: [
        {
          kind: 'fundamentals',
          last_update_at: '2020-01-02T08:00:00Z',
          max_age_days: 120,
          stale: true,
        },
      ],
    });
    const note = el.querySelector('app-data-updates.data-updates')!.textContent!;
    expect(note).toContain('Company figures last updated');
    expect(note).toContain('this strategy opens no new positions');
  });

  it('marks figures that cannot be worked out, with the reason it was given (REQ-STRAT-STATE-7)', async () => {
    const gone = figures({ unavailable: true, unavailable_detail: 'Its files are missing' });
    await load(DETAIL, HISTORY, { figures: gone, curve: [] });
    expect(el.querySelector('app-figures-note')!.textContent).toContain('Its files are missing');
    expect(el.querySelector('#perf-title')!.closest('section')!.textContent).toContain(
      'Figures unavailable',
    );
    expect(el.querySelector('h1')!.textContent).toBeTruthy();
  });

  it('keeps what it shows when a refresh fails (REQ-STRAT-STATE-6)', async () => {
    await load();
    const page = fixture.componentInstance as unknown as Record<
      'strategy' | 'sheet' | 'history',
      { reload(): void }
    >;
    const urls = {
      strategy: '/api/strategies/momentum-v3',
      sheet: '/api/strategies/momentum-v3/tearsheet',
      history: '/api/strategies/momentum-v3/history',
    } as const;
    for (const key of ['strategy', 'sheet', 'history'] as const) {
      page[key].reload();
      (await nextRequest(controller, urls[key])).flush(
        { title: 'x', status: 503 },
        { status: 503, statusText: 'x' },
      );
    }
    await settle();
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(el.querySelector('.summary-strip')!.textContent).toContain('+8.00%');
    expect(el.querySelector('app-refresh-note')).not.toBeNull();
    await openTab('Review');
    expect(el.querySelectorAll('.timeline li')).toHaveLength(2);
  });

  it('shows who changed it, what Stonks did alone and the time in UTC on hover (REQ-STRAT-AUD-3)', async () => {
    await load(DETAIL, [
      { ...HISTORY[0], automatic: true },
      { ...HISTORY[1], actor: 'user:usr_1', actor_name: 'Ann' },
    ]);
    await openTab('Review');
    const [newest, first] = [...el.querySelectorAll('.timeline li')];
    expect(newest.textContent).toContain('By Ann');
    expect(newest.textContent).toContain('Check overridden');
    expect(newest.textContent).toContain('paper period looked fine but was short');
    expect(newest.textContent).not.toContain('Automatic');
    expect(newest.querySelector('time')!.title).toBe('2026-09-10 10:00 UTC');
    expect(first.textContent).toContain('By Stonks');
    expect(first.textContent).toContain('Automatic');
  });

  it('shows the lab run behind it on the Details tab (REQ-STRAT-INV-4)', async () => {
    await load({
      ...DETAIL,
      provenance: {
        lab_run_id: 'lab_x',
        trials: 42,
        hypothesis: 'Winners keep winning.',
        premortem: 'Momentum can crash.',
        tested_from: '2020-01-02',
        tested_to: '2024-12-31',
      },
    });
    await openTab('Details');
    const lab = el.querySelector('section[aria-labelledby="lab-title"]')!;
    expect(lab.querySelector('a')!.getAttribute('href')).toBe('/lab/ledger/lab_x');
    expect(lab.textContent).toContain('42');
    expect(lab.textContent).toContain('Momentum can crash.');
    expect(el.querySelector('blockquote')!.textContent).toContain('Winners keep winning.');
    expect(el.querySelector('section[aria-labelledby="survival-title"]')!.textContent).toMatch(
      /Backtest, .*2020.* to .*2024/,
    );
  });

  it('lists its known limits on the Details tab (REQ-STRAT-INV-5)', async () => {
    await load({ ...DETAIL, provenance: { premortem: 'Momentum can crash.' } });
    await openTab('Details');
    const limits = el.querySelector('section[aria-labelledby="limits-title"]')!;
    expect(limits.textContent).toContain('Known limits');
    expect(limits.textContent).toContain('Where it can fail');
    expect(limits.textContent).toContain('Momentum can crash.');
    expect(limits.textContent).not.toContain('No limits recorded');
  });

  it('says No limits recorded when nothing is on record (REQ-STRAT-INV-5)', async () => {
    await load({
      ...DETAIL,
      applicable_asset_classes: [],
      metadata: { ...DETAIL.metadata, label_horizon_bars: 0 },
      provenance: {},
    });
    await openTab('Details');
    const limits = el.querySelector('section[aria-labelledby="limits-title"]')!;
    expect(limits.textContent).toContain('No limits recorded');
  });

  it('shows an approved strategy its trial record, never an empty page (F28)', async () => {
    await load({ ...DETAIL, status: 'active' }, HISTORY, { passed: true });
    expect(el.querySelector('.summary-strip')!.textContent).toContain('+8.00%');
    expect(el.querySelector('app-strategy-verdict')!.textContent).toContain('Worth following');
    expect(el.textContent).not.toMatch(/trades live now/i);
  });

  it('explains an approved strategy with no trial record', async () => {
    await load({ ...DETAIL, status: 'active' }, HISTORY, { passed: true, curve: [] });
    expect(el.textContent).toContain('No trial record');
    expect(el.textContent).toContain('Follow it on Paper');
    expect(el.querySelector('#perf-title + * app-time-series-chart')).toBeNull();
  });

  it('never calls the strategy live and uses the ladder words (B1)', async () => {
    await load({ ...DETAIL, status: 'active' });
    const subtitle = el.querySelector('app-page-header .standfirst')?.textContent ?? '';
    expect(subtitle).toMatch(/Momentum strategy\. Paper, .* to .*: \+8\.00%, worst drop -5\.00%\./);
    const copy = el.cloneNode(true) as HTMLElement;
    copy.querySelectorAll('.timeline .reason').forEach((r) => r.remove());
    expect(copy.textContent).not.toMatch(/(?<!go-)\blive\b|shadow|promot|regist/i);
    expect(el.querySelector('app-stage-bar [aria-current="step"]')?.textContent).toContain(
      'Approved',
    );
  });

  it('shows names, not raw ids, and keeps the id under Technical details (UX-27)', async () => {
    await load({ ...DETAIL, id: 'momentum_3fa9c21b', status: 'retired' });
    expect(el.querySelector('h1')!.textContent).toBe('Momentum 3fa9');
    await openTab('Details');
    expect(el.querySelector('details.tech')!.textContent).toContain('momentum_3fa9c21b');
  });

  it('keeps research, parameters and robustness tests on the Details tab (F29)', async () => {
    await load();
    expect(el.querySelector('section[aria-labelledby="research-title"]')).toBeNull();
    await openTab('Details');
    const text = el.textContent ?? '';
    expect(text).toContain('Lookback');
    expect(text).toContain('Top n');
    expect(text).toContain('["AAPL.US","MSFT.US"]');
    const research = el.querySelector('section[aria-labelledby="research-title"]')!;
    expect(research.querySelector('blockquote')?.textContent).toContain(
      'Recent winners keep winning',
    );
    expect(research.textContent).toContain('21 periods');
    expect(research.textContent).not.toMatch(/\bbars?\b/);
    const reports = el.querySelectorAll('.report');
    expect(reports.length).toBe(2);
    const headings = [...el.querySelectorAll('.report h3')].map((h) => h.textContent?.trim());
    expect(headings[0]).toContain('Out of sample');
    expect(reports[0].textContent).toContain('12.34%');
    expect(reports[1].classList).toContain('failed');
    expect(el.querySelector('details.tech')?.textContent).toContain(
      'stonks.strategies.momentum.MomentumStrategy',
    );
  });

  it('puts the results of its test book on the Results tab, with the printable tear sheet', async () => {
    await load();
    await openTab('Results');
    const tiles = [...el.querySelectorAll('app-stat-tile')].map((t) => t.textContent ?? '');
    expect(tiles.join(' ')).toContain('Days on trial');
    expect(el.querySelector('a[href="/strategies/momentum-v3/tearsheet"]')?.textContent).toContain(
      'Printable tear sheet',
    );
    expect(el.textContent).toContain('No real money');
  });

  it('shows the approval check and the status history newest first on Review', async () => {
    await load();
    await openTab('Review');
    const checks = el.querySelector('app-golive-check-list')!;
    expect(checks.textContent).toContain('Trial days');
    expect(checks.textContent).toContain('Before you approve');
    const items = el.querySelectorAll('.timeline li');
    expect(items.length).toBe(2);
    expect(items[0].textContent).toContain('Check overridden');
    expect(items[0].textContent).toContain('Approval check failed');
    expect(items[0].classList).toContain('override');
    // The system is "Stonks", not a service id (F31).
    expect(items[1].textContent).toContain('By Stonks');
    expect(historyEntries(HISTORY).map((h) => h.id)).toEqual([2, 1]);
  });

  it('keeps the page when only the history fails', async () => {
    const retired = { ...DETAIL, status: 'retired' as const };
    (await nextRequest(controller, '/api/strategies/momentum-v3')).flush(retired);
    (await nextRequest(controller, '/api/strategies/momentum-v3/history')).flush(
      { title: 'Server error', status: 500, detail: 'boom' },
      { status: 500, statusText: 'Server Error' },
    );
    (await nextRequest(controller, '/api/strategies/momentum-v3/tearsheet')).flush(
      sheetFor(retired),
    );
    (await nextRequest(controller, '/api/orders')).flush(page([]));
    await settle();
    expect(el.querySelector('app-follow-panel')).toBeNull();
    await openTab('Review');
    expect(el.textContent).toContain('Could not load the status history');
  });

  it('offers to follow a strategy on trial or approved, not a retired one', async () => {
    await load();
    expect(el.querySelector('app-follow-panel')).not.toBeNull();
  });

  it('offers Approve in the header only once the check passed (UX-23)', async () => {
    await load(DETAIL, HISTORY, { passed: true });
    expect(button(LIFECYCLE.live.label)!.classList).toContain('btn-primary');
    expect(button('Override…')).toBeUndefined();
    // Retire is never in the header next to the kill switch (M9).
    expect(button(LIFECYCLE.stop.label)).toBeUndefined();
  });

  it('keeps Retire quiet on the Review tab, never red (M9)', async () => {
    await load();
    await openTab('Review');
    const retire = button(LIFECYCLE.stop.label, 'section[aria-labelledby="status-title"]')!;
    expect(retire.classList).not.toContain('btn-danger');
    expect(retire.classList).not.toContain('btn-primary');
    retire.click();
    await settle();
    const form = dialogForm(el)!;
    expect(form.textContent).toContain('Retire momentum-v3?');
    expect(form.querySelector('button.btn-danger')).toBeNull();
    expect(fillDialog(fixture, { reason: '   ' }).disabled).toBe(true);
    Array.from(form.querySelectorAll('button'))
      .find((b) => b.textContent?.trim() === 'Cancel')!
      .click();
    await settle();
    expect(dialogForm(el)).toBeNull();
    expect(controller.match(() => true)).toEqual([]);

    button(LIFECYCLE.stop.label, 'section[aria-labelledby="status-title"]')!.click();
    await settle();
    answerDialog(fixture, { reason: 'Edge is gone' });
    const post = await nextRequest(controller, '/api/strategies/momentum-v3/retire', 'POST');
    expect(post.request.body).toEqual({ reason: 'Edge is gone', override: false });
    post.flush({ ...DETAIL, status: 'retired' });
    await reloaded('retired');
  });

  it('says who it told after a status change, without a reload (REQ-STRAT-STATE-9)', async () => {
    const success = vi.spyOn(toasts, 'success');
    await load();
    await openTab('Review');
    button(LIFECYCLE.stop.label, 'section[aria-labelledby="status-title"]')!.click();
    await settle();
    answerDialog(fixture, { reason: 'Edge is gone' });
    const post = await nextRequest(controller, '/api/strategies/momentum-v3/retire', 'POST');
    post.flush({ ...DETAIL, status: 'retired', notified: { people: 2, you: false } });
    await reloaded('retired');
    expect(success).toHaveBeenCalledWith(
      expect.stringContaining('Stonks told 2 people who follow it.'),
    );
  });

  it('marks a strategy another member built and lets anyone report it (REQ-STRAT-SEC-10)', async () => {
    vi.spyOn(TestBed.inject(SessionService), 'me').mockReturnValue({
      user_id: 'usr_alice',
    } as ReturnType<SessionService['me']>);
    const success = vi.spyOn(toasts, 'success');
    await load({ ...DETAIL, status: 'shadow', created_by: 'usr_bob', author: 'Bob' });
    expect(el.querySelector('.title-meta')?.textContent).toContain('Built by another member, Bob.');
    const report = button('Report it to the admins', '.report-line')!;
    report.click();
    await settle();
    expect(dialogForm(el)!.textContent).toContain('Nothing about the strategy changes');
    answerDialog(fixture, { reason: 'Misleading name' });
    const post = await nextRequest(controller, '/api/strategies/momentum-v3/report', 'POST');
    expect(post.request.body).toEqual({ reason: 'Misleading name' });
    post.flush({ reported: true });
    await settle();
    expect(success).toHaveBeenCalledWith(expect.stringContaining('The admins have your report'));
  });

  it('does not mark your own strategy or a starter (REQ-STRAT-SEC-10)', async () => {
    vi.spyOn(TestBed.inject(SessionService), 'me').mockReturnValue({
      user_id: 'usr_alice',
    } as ReturnType<SessionService['me']>);
    await load({ ...DETAIL, status: 'shadow', created_by: 'usr_alice' });
    expect(el.textContent).not.toContain('Built by another member');
    expect(el.querySelector('.report-line')).toBeNull();
  });

  it('a strategy on trial that fails shows no Approve, admins get Override (UX-23)', async () => {
    await load();
    expect(button(LIFECYCLE.live.label)).toBeUndefined();
    const override = button('Override…')!;
    expect(override.classList).not.toContain('btn-primary');
    override.click();
    await ticketReads(false);
    const form = dialogForm(el)!;
    expect(form.textContent).toContain('without passing the check');
    expect(form.querySelector('.ticket')).not.toBeNull();
    // A paper broker: the words match the PAPER stamp, and no red button (B2).
    expect(form.textContent).toContain('No real money moves');
    expect(form.textContent).not.toMatch(/real orders/i);
    expect(form.querySelector('button.btn-danger')).toBeNull();
    answerDialog(fixture, { reason: 'Owner accepts a short paper period', typed: 'override' });
    const post = await nextRequest(controller, '/api/strategies/momentum-v3/promote', 'POST');
    expect(post.request.body).toEqual({
      reason: 'Owner accepts a short paper period',
      override: true,
    });
    post.flush({ ...DETAIL, status: 'active' });
    await reloaded('active');
  });

  it('a retired strategy offers only Put on trial (UX-23)', async () => {
    await load({ ...DETAIL, status: 'retired' });
    const labels = [...el.querySelectorAll('app-page-header button')].map((b) =>
      b.textContent?.trim(),
    );
    expect(labels).toEqual([LIFECYCLE.paper.label, 'Ask the assistant']);
  });

  /** The reader's own follow of this strategy, and the portfolio it trades. */
  const OWN = { strategy_id: DETAIL.id, portfolio_id: 'pf_real', mode: 'auto', enabled: true };
  const REAL_BOOK = { id: 'pf_real', name: 'Real', trading: 'live', live_stage: 'live_small' };

  it('shows the LIVE stamp when your default portfolio trades it at a real broker', async () => {
    await load({ ...DETAIL, status: 'active' }, HISTORY, { broker: REAL });
    // Not known yet: no stamp at all rather than a wrong one (U-03).
    expect(el.querySelector('app-page-header app-mode-stamp')).toBeNull();
    await recordReads([OWN], [REAL_BOOK]);
    expect(el.querySelector('app-page-header app-mode-stamp')!.textContent).toContain('LIVE');
    // Its trial figures stay simulated, whatever its followers trade (REQ-QUAL-COMP-2).
    expect(el.querySelector('app-disclaimer')!.textContent).toContain('simulated with paper money');
  });

  it('stamps LIVE when your own portfolio trades it with real money (STRAT-UI-4)', async () => {
    const golive = { ...goLiveReport(DETAIL.id, true), real_money_books: 1 };
    await load({ ...DETAIL, status: 'active' }, HISTORY, { golive });
    await recordReads([OWN], [REAL_BOOK]);
    const stamp = el.querySelector('app-page-header .title-meta app-mode-stamp .stamp')!;
    expect(stamp.getAttribute('data-mode')).toBe('live');
    expect(el.querySelector('app-page-header .title-meta')!.textContent).toContain(
      'You follow it with real money.',
    );
  });

  it("stamps PAPER for a reader with pretend money, and names others' real money in words (U-03)", async () => {
    const golive = { ...goLiveReport(DETAIL.id, true), real_money_books: 1 };
    await load({ ...DETAIL, status: 'active' }, HISTORY, { golive });
    await recordReads(
      [{ ...OWN, portfolio_id: 'pf_paper', mode: 'paper' }],
      [{ id: 'pf_paper', name: 'Main', trading: 'paper', live_stage: 'sim_paper' }],
    );
    const meta = el.querySelector('app-page-header .title-meta')!;
    expect(meta.querySelector('.stamp')!.getAttribute('data-mode')).toBe('paper');
    expect(meta.textContent).toContain('Some members use it with real money.');
  });

  it('shows no stamp when your own portfolios cannot be read, never a wrong one', async () => {
    await load({ ...DETAIL, status: 'active' }, HISTORY, { broker: REAL });
    const fail = { status: 503, statusText: 'Unavailable' };
    (await nextRequest(controller, '/api/subscriptions')).flush({}, fail);
    (await nextRequest(controller, '/api/portfolios')).flush({}, fail);
    await settle();
    expect(el.querySelector('app-page-header app-mode-stamp')).toBeNull();
  });

  it('never stamps PAPER on a guess: no stamp when nothing could be counted or read', async () => {
    await load({ ...DETAIL, status: 'active' }, HISTORY, {
      golive: null,
      broker: { ...SIMULATED, real_money_books: 1, trades_real_money: true },
    });
    const fail = { status: 503, statusText: 'Unavailable' };
    (await nextRequest(controller, '/api/subscriptions')).flush({}, fail);
    (await nextRequest(controller, '/api/portfolios')).flush({}, fail);
    await settle();
    const meta = el.querySelector('app-page-header .title-meta')!;
    expect(meta.querySelector('.stamp')).toBeNull();
    expect(meta.textContent).toContain('Could not read whether its followers trade real money.');
    expect(meta.textContent).not.toContain('Tested on its own paper book.');
  });

  it('draws the record of each of your portfolios that trade it, on paper too (REQ-LEAD-GAP-2)', async () => {
    await load({ ...DETAIL, status: 'active' });
    button('Results', 'app-page-tabs')!.click();
    await settle();
    await recordReads(
      [
        { strategy_id: DETAIL.id, portfolio_id: 'pf_real', mode: 'auto' },
        { strategy_id: DETAIL.id, portfolio_id: 'pf_paper', mode: 'paper' },
      ],
      [
        { id: 'pf_real', name: 'Real', trading: 'live', live_stage: 'live_small' },
        { id: 'pf_paper', name: 'Main', trading: 'paper', live_stage: 'sim_paper' },
      ],
    );
    expect(el.querySelectorAll('app-live-record-card').length).toBe(2);
  });

  it('shows no record when none of your portfolios trades it (REQ-LEAD-GAP-2)', async () => {
    await load({ ...DETAIL, status: 'active' });
    await openTab('Results');
    expect(el.querySelector('app-live-record-card')).toBeNull();
  });

  it('never stamps LIVE on a strategy still on trial, whatever its followers (STRAT-UI-4)', async () => {
    const golive = { ...goLiveReport(DETAIL.id, true), real_money_books: 1 };
    await load({ ...DETAIL, status: 'shadow' }, HISTORY, { golive });
    await recordReads([], []);
    const stamp = el.querySelector('app-page-header .title-meta app-mode-stamp .stamp')!;
    expect(stamp.getAttribute('data-mode')).toBe('paper');
  });

  it('shows the PAPER stamp for an approved strategy on a paper broker', async () => {
    await load({ ...DETAIL, status: 'active' });
    expect(el.querySelector('app-page-header app-mode-stamp')!.textContent).toContain('PAPER');
    // The status reads once, on the ladder, not again as a pill in the header (F114).
    expect(el.querySelector('app-page-header .title-meta app-status-pill')).toBeNull();
    expect(el.querySelector('app-stage-bar [aria-current="step"]')?.textContent).toContain(
      'Approved',
    );
  });

  it('approves with a reason and a hold after showing the approval check', async () => {
    await load(DETAIL, HISTORY, { passed: true });
    const success = vi.spyOn(toasts, 'success');

    button(LIFECYCLE.live.label)!.click();
    await ticketReads(true);

    const form = dialogForm(el)!;
    expect(form.querySelector('.ticket app-mode-stamp')!.textContent).toContain('PAPER');
    expect(form.textContent).toContain('Approval ticket');
    expect(form.textContent).toContain('No real money moves');
    expect(form.textContent).toContain('Approve momentum-v3?');
    expect(form.textContent).toMatch(/(Go-live|Approval) check passed/);
    expect(isHoldDialog(el)).toBe(true);
    expect(form.querySelector('input')).toBeNull();
    expect(fillDialog(fixture, { reason: '' }).disabled).toBe(true);
    answerDialog(fixture, { reason: 'Trial passed the check' });

    const post = await nextRequest(controller, '/api/strategies/momentum-v3/promote', 'POST');
    expect(post.request.body).toEqual({ reason: 'Trial passed the check', override: false });
    post.flush({ ...DETAIL, status: 'active' });
    await reloaded('active');

    expect(success).toHaveBeenCalledWith(LIFECYCLE.live.done('momentum-v3'));
    expect(button(LIFECYCLE.live.label)).toBeUndefined();
  });

  it('offers an override with a long reason when the check refuses (409)', async () => {
    await load(DETAIL, HISTORY, { passed: true });
    const error = vi.spyOn(toasts, 'error');

    button(LIFECYCLE.live.label)!.click();
    await ticketReads(false);
    answerDialog(fixture, { reason: 'Try it' });

    (await nextRequest(controller, '/api/strategies/momentum-v3/promote', 'POST')).flush(
      { title: 'Conflict', status: 409, detail: 'go-live gate failed: min_days' },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();

    const form = dialogForm(el)!;
    expect(form.textContent).toMatch(/The (go-live|approval) check refused momentum-v3/);
    expect(form.textContent).toContain('Trial days');
    expect(error).not.toHaveBeenCalled();
    expect(fillDialog(fixture, { reason: 'too short', typed: 'override' }).disabled).toBe(true);
    answerDialog(fixture, { reason: 'Owner accepts a short paper period', typed: 'override' });

    const post = await nextRequest(controller, '/api/strategies/momentum-v3/promote', 'POST');
    expect(post.request.body).toEqual({
      reason: 'Owner accepts a short paper period',
      override: true,
    });
    post.flush({ ...DETAIL, status: 'active' });
    await reloaded('active');
  });

  it('puts an approved strategy back on trial from the Review tab', async () => {
    await load({ ...DETAIL, status: 'active' }, HISTORY, { passed: true });
    await openTab('Review');
    const scope = 'section[aria-labelledby="status-title"]';
    expect(button(LIFECYCLE.pause.label, scope)).toBeDefined();
    expect(button(LIFECYCLE.stop.label, scope)).toBeDefined();
  });

  it('records a review that ends in watching or retiring, with a reason (REQ-STRAT-MON-5)', async () => {
    const success = vi.spyOn(toasts, 'success');
    const active = {
      ...DETAIL,
      status: 'active' as const,
      review: { due: true, tier: 'paper' as const, next_review_on: '2026-09-01' },
    };
    const url = '/api/strategies/momentum-v3/review';
    const scope = 'section[aria-labelledby="periodic-title"]';
    await load(active, HISTORY, { passed: true });
    await openTab('Review');

    button('Keep watching…', scope)!.click();
    await settle();
    expect(dialogForm(el)!.textContent).toContain('It keeps trading.');
    expect(fillDialog(fixture, { reason: '  ' }).disabled).toBe(true);
    answerDialog(fixture, { reason: 'Costs went up' });
    const watch = await nextRequest(controller, url, 'POST');
    expect(watch.request.body).toEqual({ outcome: 'watch', notes: 'Costs went up' });
    const watched = {
      ...active,
      review: { ...active.review, due: false, last_outcome: 'watch' as const },
    };
    watch.flush(watched);
    (await nextRequest(controller, '/api/strategies/momentum-v3')).flush(watched);
    await settle();
    expect(success).toHaveBeenCalledWith('Review recorded. momentum-v3 is being watched.');
    expect(el.querySelector(scope)!.textContent).toContain('It is being watched closely.');

    button('Retire after review…', scope)!.click();
    await settle();
    answerDialog(fixture, { reason: 'Edge is gone' });
    const retire = await nextRequest(controller, url, 'POST');
    expect(retire.request.body).toEqual({ outcome: 'retire', notes: 'Edge is gone' });
    retire.flush({ ...DETAIL, status: 'retired' });
    await reloaded('retired');
  });

  it('marks a review as passed without asking for a reason (REQ-STRAT-MON-5)', async () => {
    await load({ ...DETAIL, status: 'active' }, HISTORY, { passed: true });
    await openTab('Review');
    button('Mark reviewed', 'section[aria-labelledby="periodic-title"]')!.click();
    const post = await nextRequest(controller, '/api/strategies/momentum-v3/review', 'POST');
    expect(post.request.body).toEqual({ outcome: 'passed', notes: '' });
    post.flush({ ...DETAIL, status: 'active' });
    (await nextRequest(controller, '/api/strategies/momentum-v3')).flush({
      ...DETAIL,
      status: 'active',
    });
    await settle();
  });

  it('says No access when the strategy is missing (REQ-UX-NAV-13)', async () => {
    (await nextRequest(controller, '/api/strategies/momentum-v3')).flush(
      { title: 'Not Found', status: 404, detail: 'no strategy with id momentum-v3' },
      { status: 404, statusText: 'Not Found' },
    );
    (await nextRequest(controller, '/api/strategies/momentum-v3/history')).flush(page([]));
    (await nextRequest(controller, '/api/strategies/momentum-v3/tearsheet')).flush(
      { title: 'Not Found', status: 404, detail: 'no strategy with id momentum-v3' },
      { status: 404, statusText: 'Not Found' },
    );
    (await nextRequest(controller, '/api/orders')).flush(page([]));
    await settle();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('No access');
  });

  it('gives a strategy made of rules a Rules tab with its map, and no other one (REQ-FLOW-MIG-3)', async () => {
    const tabs = () =>
      [...el.querySelectorAll('app-page-tabs button')].map((b) => b.textContent!.trim());
    await load({ ...DETAIL, class_path: 'stonks.strategies.rule_based:RuleStrategy' });
    expect(tabs()).toContain('Rules');
    await openTab('Rules');
    for (let i = 0; i < 50 && !el.querySelector('app-strategy-rules'); i++) await settle();
    (await nextRequest(controller, '/api/studio/strategies/momentum-v3/flow')).flush({
      ...dipFlow(),
      strategy_id: 'momentum-v3',
    });
    (await nextRequest(controller, '/api/studio/blocks')).flush(CATALOGUE);
    // the map is a chunk of its own, so how long it takes to load is not ours to say
    await vi.waitFor(
      async () => {
        await settle();
        expect(el.querySelector('app-strategy-rules')!.textContent).toContain('Buy when');
      },
      { timeout: 20_000 },
    );
  }, 30_000);

  it('gives a strategy of any other kind no Rules tab', async () => {
    await load();
    expect(
      [...el.querySelectorAll('app-page-tabs button')].map((b) => b.textContent!.trim()),
    ).not.toContain('Rules');
  });

  describe('permissions (UI-06)', () => {
    it('disables the status actions with a reason for non-admins', async () => {
      allowed.set(false);
      await load(DETAIL, HISTORY, { passed: true });
      expect(button(LIFECYCLE.live.label)!.disabled).toBe(true);
      expect(el.querySelector('app-page-header app-permission-note')?.textContent).toContain(
        'Admins only.',
      );
      button(LIFECYCLE.live.label)!.click();
      await settle();
      expect(dialogForm(el)).toBeNull();
    });

    it('lets a trader approve, and leaves stepping back to its author and admins (S10)', async () => {
      await load({ ...DETAIL, can_manage: false }, HISTORY, { passed: true });
      expect(button(LIFECYCLE.live.label)!.disabled).toBe(false);
      await openTab('Review');
      const scope = 'section[aria-labelledby="status-title"]';
      expect(button(LIFECYCLE.stop.label, scope)!.disabled).toBe(true);
      expect(el.textContent).toContain(
        'Only the person who made this strategy or an admin can do this.',
      );
    });

    it('hides the Model versions tab from those who cannot run the Lab (F29)', async () => {
      allowed.set(false);
      await load();
      const tabs = [...el.querySelectorAll('app-page-tabs button')].map((b) =>
        b.textContent?.trim(),
      );
      expect(tabs).toEqual(['Overview', 'Results', 'Review', 'Details']);
    });
  });

  describe('stage bar (UI-11)', () => {
    const current = () => el.querySelector('app-stage-bar [aria-current="step"]')?.textContent;

    it('shows On trial and links to the Review tab while the check fails', async () => {
      await load();
      expect(current()).toContain('On trial');
      const link = el.querySelector<HTMLAnchorElement>('app-stage-bar a')!;
      expect(link.getAttribute('href')).toBe('/strategies/momentum-v3?tab=review');
    });

    it('says ready to approve once the check passes, with Approve in the header only', async () => {
      await load(DETAIL, HISTORY, { passed: true });
      expect(current()).toContain('ready to approve');
      expect(el.querySelector('app-stage-bar button')).toBeNull();
      expect(button(LIFECYCLE.live.label)).toBeDefined();
    });
  });

  describe('orders', () => {
    it('lists recent orders with the side mark', async () => {
      await load({ ...DETAIL, status: 'active' }, HISTORY, { orders: [ORDER] });
      const orders = el.querySelector('section[aria-labelledby="orders-title"]')!;
      expect(orders.textContent).toContain('AAPL.US');
      expect(orders.querySelector('app-side-tag')?.textContent).toContain('Buy');
    });

    it("asks for this strategy's orders only", async () => {
      const retired = { ...DETAIL, status: 'retired' as const };
      (await nextRequest(controller, '/api/strategies/momentum-v3')).flush(retired);
      (await nextRequest(controller, '/api/strategies/momentum-v3/history')).flush(page([]));
      (await nextRequest(controller, '/api/strategies/momentum-v3/tearsheet')).flush(
        sheetFor(retired),
      );
      const req = await nextRequest(controller, '/api/orders');
      expect(req.request.urlWithParams).toContain('strategy_id=momentum-v3');
      req.flush(page([]));
      await settle();
      expect(el.textContent).toContain('No orders yet');
    });
  });

  it('names it once, in words, and tests a Studio strategy again in Studio (NAMES, NB-09)', async () => {
    await load({ ...DETAIL, name: 'Admin trend rule', draft_id: 'draft_9', kind: 'Studio rules' });
    expect(el.querySelector('h1')?.textContent).toContain('Admin trend rule');
    const again = [...el.querySelectorAll('app-page-header .actions a')].find((a) =>
      a.textContent?.includes('Test the draft'),
    );
    expect(again?.getAttribute('href')).toBe('/studio/draft_9?tab=test');
    expect(el.textContent).toContain('Stocks, Crypto');
    expect(el.textContent).toContain('Studio rules');
  });

  it('says Too early to tell for ratios after a few trial days (R09)', async () => {
    await load();
    await openTab('Results');
    const tiles = el.querySelector('.tiles')!.textContent!;
    expect(tiles).toContain('Too early to tell');
    expect(tiles).toContain('+8.00%');
  });

  it('hides Model versions for a strategy that learns nothing (NB-16)', async () => {
    await load();
    const tabs = [...el.querySelectorAll('app-page-tabs button')].map((b) => b.textContent?.trim());
    expect(tabs).not.toContain('Model versions');
  });

  /** The page reads the versions once for the header badge, the tab reads them again. */
  async function flushVersions(items: unknown[] = []): Promise<void> {
    (await nextRequest(controller, '/api/strategies/momentum-v3/versions')).flush(page(items));
    await settle();
  }
  const VERSIONS = [
    { strategy_id: 'momentum-v3', version: 1, status: 'live', created_at: '2026-09-01T10:00:00Z' },
    {
      strategy_id: 'momentum-v3',
      version: 2,
      status: 'candidate',
      created_at: '2026-09-19T06:00:00Z',
    },
  ];

  it('says a candidate is under test, and since when (REQ-STRAT-STATE-10)', async () => {
    await load({ ...DETAIL, retrainable: true });
    await flushVersions(VERSIONS);
    const badge = el.querySelector('app-page-header .candidate-badge');
    expect(badge?.textContent).toContain('Candidate under test since');
    expect(badge?.textContent).toContain('2026');
  });

  it('shows no candidate badge without a candidate, or to a role without versions', async () => {
    await load({ ...DETAIL, retrainable: true });
    await flushVersions(VERSIONS.slice(0, 1));
    expect(el.querySelector('.candidate-badge')).toBeNull();
  });

  it('never asks for the versions for a role that cannot see them', async () => {
    allowed.set(false);
    await load({ ...DETAIL, retrainable: true });
    controller.expectNone((r) => r.url.endsWith('/versions'));
    expect(el.querySelector('.candidate-badge')).toBeNull();
  });

  it('says the wrapper chain in words and how often it is reviewed (REQ-STRAT-WRAP-6)', async () => {
    const words = 'Momentum, only when the market is above its 200-day average';
    const review = { due: false, tier: 'paper' as const, every_days: 180 };
    await load({ ...DETAIL, kind: 'Bear market filter', in_words: words, review });
    expect(el.querySelector('app-page-header .meta-note')!.textContent).toContain(`${words}.`);
    expect(el.querySelector('.about-slot')!.textContent).toContain(words);
    expect(el.querySelector('.about-slot')!.textContent).toContain('Reviewed every 180 days');
  });

  it('offers the full history as CSV and JSON to admins only (REQ-STRAT-AUD-5)', async () => {
    await load();
    await openTab('Review');
    const buttons = [...el.querySelectorAll<HTMLButtonElement>('.history-files button')];
    expect(buttons.map((b) => b.textContent!.trim())).toEqual(['CSV', 'JSON']);
    buttons[1].click();
    const req = await nextRequest(controller, '/api/strategies/momentum-v3/history/export');
    expect(req.request.urlWithParams).toContain('format=json');
    req.flush(new Blob(['denied']), { status: 403, statusText: 'Forbidden' });
    allowed.set(false);
    await settle();
    expect(el.querySelector('.history-files')).toBeNull();
  });

  it('opens the Model versions tab and keeps it in the address', async () => {
    await load({ ...DETAIL, retrainable: true });
    await flushVersions();
    await openTab('Model versions');
    (await nextRequest(controller, '/api/strategies/momentum-v3/versions')).flush(page([]));
    (await nextRequest(controller, '/api/strategies/momentum-v3/versions/history')).flush(page([]));
    await settle();
    expect(el.querySelector('app-model-versions-panel')).toBeTruthy();
    expect(el.querySelector('#perf-title')).toBeNull();
    expect(el.textContent).toContain('No model versions');
  });

  it('opens on the versions tab from ?tab=versions', async () => {
    fixture.componentRef.setInput('tab', 'versions');
    fixture.detectChanges();
    await load({ ...DETAIL, retrainable: true });
    // the header badge and the tab each read the versions
    await settle();
    const reads = controller.match((r) => /\/momentum-v3\/versions(\?|$)/.test(r.urlWithParams));
    expect(reads).toHaveLength(2);
    for (const read of reads) read.flush(page([]));
    (await nextRequest(controller, '/api/strategies/momentum-v3/versions/history')).flush(page([]));
    await settle();
    expect(el.querySelector('app-model-versions-panel')).toBeTruthy();
  });
});

describe('strategy page helpers', () => {
  it('states the stop point and what a breach does (REQ-STRAT-MON-7)', () => {
    expect(quitLimitWords(QUIT_RULE)).toBe('A drawdown past 7.50% (1.5x its backtest)');
    expect(quitLimitWords({ ...QUIT_RULE, limit: null })).toContain('None yet');
    expect(autoDemoteWords(QUIT_RULE)).toContain('Off while no one follows it automatically');
    const live = { ...QUIT_RULE, followed_with_real_money: true, auto_demote: true };
    expect(autoDemoteWords(live)).toContain('a breach moves it back to On trial');
    expect(autoDemoteWords({ ...QUIT_RULE, auto_demote_setting: 'never' })).toContain(
      'only alerts',
    );
  });

  it('says who uses it and how often it is reviewed (REQ-STRAT-INV-7)', () => {
    expect(tierWords({ due: false, tier: 'real_money', every_days: 90 })).toBe(
      'Real money. Reviewed every 90 days once approved.',
    );
    expect(tierWords({ due: false, tier: 'research', every_days: 365 })).toContain('nobody');
    expect(tierWords(undefined)).toBe('');
  });

  it('offers one forward step in the header and quiet steps back elsewhere', () => {
    expect(detailActions('shadow', true, false).map((a) => a.label)).toEqual(['Approve']);
    expect(detailActions('shadow', false, true).map((a) => a.label)).toEqual(['Override…']);
    expect(detailActions('shadow', false, false)).toEqual([]);
    expect(detailActions('active', true, true)).toEqual([]);
    expect(detailActions('retired', null, true).map((a) => a.label)).toEqual(['Put on trial']);
    expect(statusActions('active').map((a) => a.label)).toEqual(['Back on trial', 'Retire']);
    expect(statusActions('shadow').map((a) => a.label)).toEqual(['Retire']);
    expect(statusActions('retired')).toEqual([]);
  });

  it('reads tabs from the address and names the system Stonks', () => {
    expect(asTab('review')).toBe('review');
    expect(asTab('nope')).toBe('overview');
    expect(asTab(undefined)).toBe('overview');
    expect(actorName('service:system')).toBe('Stonks');
    expect(actorName('user:ann')).toBe('ann');
    expect(actorName('service:cli')).toBe('An admin on the server');
    expect(actorName('user:usr_98cea170b5a3')).toBe('A closed account');
    expect(actorWords('service:system', null, 'me')).toBe('Stonks');
    expect(actorWords('user:usr_1', 'Ann', 'me')).toBe('Ann');
    expect(actorWords('user:me', 'Ann', 'me')).toBe('You');
    expect(actorWords('user:usr_1', null, 'me')).toBe('Another person');
    expect(actorWords('service:cli', null, 'me')).toBe('An admin on the server');
  });

  it('computes performance from the P&L rows', () => {
    expect(paperPerformance([])).toBeNull();
    expect(paperPerformance(PNL)).toMatchObject({
      totalReturn: 0.08,
      maxDrawdown: -0.05,
      days: 3,
    });
  });

  it('counts one trial day per snapshot row, never days_elapsed (NB-13)', () => {
    const rows = Array.from({ length: 10 }, (_, i) => ({
      ...PNL[0],
      day: `2026-09-${String(i + 1).padStart(2, '0')}`,
      days_elapsed: i === 9 ? 1 : i,
    }));
    expect(paperPerformance(rows)?.days).toBe(10);
  });

  it('says Added as for the first status and only the reason without one (R21)', () => {
    const entries = historyEntries([
      { ...HISTORY[0], id: 7, from_status: null, to_status: 'shadow' },
      { ...HISTORY[0], id: 8, from_status: null, to_status: null, kind: 'config' },
      { ...HISTORY[1], id: 9 },
    ]);
    expect(Object.fromEntries(entries.map((e) => [e.id, e.shape]))).toEqual({
      7: 'added',
      8: 'note',
      9: 'move',
    });
  });
});
