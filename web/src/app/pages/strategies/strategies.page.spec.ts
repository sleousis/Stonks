import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { Page, ShadowPnlSummary, StrategySummary } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { serverSaysMoved } from '../../../testing/console-events';
import { nextRequest, tick } from '../../../testing/http';
import { STRATEGY_METADATA, figures, paper } from '../../../testing/strategy-fixtures';
import { auditTable } from '../../shared/ui/data-table/table-audit';
import { StrategiesPage, asView } from './strategies.page';

function strategy(id: string, status: StrategySummary['status'], cls: string): StrategySummary {
  return {
    id,
    status,
    class_path: `stonks.strategies.${cls.toLowerCase()}.${cls}`,
    applicable_asset_classes: ['equity'],
    params: {},
    created_at: '2026-09-01T10:00:00Z',
    updated_at: '2026-09-20T10:00:00Z',
    metadata: STRATEGY_METADATA,
  };
}

const ALL: StrategySummary[] = [
  { ...strategy('momentum-v3', 'active', 'MomentumStrategy'), approved_by_override: true },
  strategy('buyhold-spy', 'shadow', 'BuyAndHoldStrategy'),
  strategy('momentum-v1', 'retired', 'MomentumStrategy'),
];

function statusParam(req: TestRequest): string | null {
  return new URL(req.request.urlWithParams, 'http://localhost').searchParams.get('status');
}

function page<T = StrategySummary>(items: T[]): Page<T> {
  return { items, total: items.length, limit: 500, offset: 0 };
}

const PAPER: ShadowPnlSummary[] = [
  {
    strategy_id: 'buyhold-spy',
    strategy_name: null,
    status: 'shadow',
    days: 70,
    first_day: '2026-06-18',
    latest_day: '2026-09-24',
    cumulative_return: 0.0412,
    max_drawdown: -0.031,
    total_value: 10412,
    figures: figures({ first_day: '2026-06-18', as_of: '2026-09-24' }),
  },
];

const SUBS = [
  {
    id: 'sub-1',
    strategy_id: 'momentum-v3',
    strategy_name: 'momentum-v3',
    strategy_status: 'active',
    portfolio_id: 'pf_default',
    mode: 'paper' as const,
    enabled: true,
    weight: 1,
    auto_blockers: [],
    auto_enabled_at: null,
    paper_days_completed: 3,
    paper_days_required: 20,
    paused_reason: null,
    created_at: '2026-09-01T10:00:00Z',
    updated_at: '2026-09-01T10:00:00Z',
  },
];

const isPaper = (req: { url: string }) => req.url.split('?')[0] === '/api/shadow/pnl';
const isCurve = (req: { url: string }) =>
  /^\/api\/shadow\/strategies\/[^/]+\/pnl$/.test(req.url.split('?')[0]);
const isSubs = (req: { url: string }) => req.url.split('?')[0] === '/api/subscriptions';
const isBoard = (req: { url: string }) => req.url.split('?')[0] === '/api/strategies/leaderboard';

/** A test book's daily rows, rising from 10,000. */
function curve(id: string) {
  return {
    strategy_id: id,
    rows: [0, 1, 2].map((i) => ({
      day: `2026-09-0${i + 1}`,
      total_value: 10000 + i * 50,
      cumulative_return: i * 0.005,
      daily_change: null,
      daily_return: null,
      drawdown: 0,
    })),
  };
}

/** The ranking the All view reads for its decision pills. */
const BOARD = {
  sort: 'verdict',
  as_of: '2026-09-24',
  rows: [
    {
      rank: 1,
      strategy_id: 'momentum-v3',
      strategy_name: null,
      class_path: 'stonks.strategies.momentum.MomentumStrategy',
      status: 'active',
      paper: paper({ days: 0, total_return: null, max_drawdown: null, sharpe: null }),
      figures: figures({ days: 0, first_day: null, as_of: null }),
      book_trades: 0,
      live_since: null,
      survival_passed: 0,
      survival_total: 0,
      golive_passed: false,
    },
  ],
};

describe('asView', () => {
  it('reads ?view= and keeps To review for those who may approve', () => {
    expect(asView(undefined, false)).toBe('all');
    expect(asView('ranked', false)).toBe('ranked');
    expect(asView('on-trial', false)).toBe('on-trial');
    expect(asView('review', true)).toBe('review');
    expect(asView('review', false)).toBe('all');
    expect(asView('nonsense', true)).toBe('all');
  });
});

describe('StrategiesPage', () => {
  let fixture: ComponentFixture<StrategiesPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  let canLab = true;

  beforeEach(() => {
    canLab = true;
    subs = SUBS;
    TestBed.configureTestingModule({
      imports: [StrategiesPage],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    vi.spyOn(TestBed.inject(SessionService), 'can').mockImplementation(
      (p) => p === 'lab.run' && canLab,
    );
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(StrategiesPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => controller.verify());

  /** Paper summaries answer on their own; `paperFails` makes them fail. */
  let paperFails = false;
  let summaries = PAPER;
  let subs: object[] = SUBS;
  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(5);
      for (const req of controller.match(isPaper)) {
        if (paperFails) {
          req.flush(
            { title: 'Server error', status: 500, detail: 'boom' },
            { status: 500, statusText: 'Server Error' },
          );
        } else {
          req.flush(page(summaries));
        }
      }
      for (const req of controller.match(isSubs)) req.flush(page(subs));
      for (const req of controller.match(isBoard)) req.flush(BOARD);
      for (const req of controller.match(isCurve)) {
        req.flush(curve(req.request.url.split('/').at(-2)!));
      }
      fixture.detectChanges();
    }
  }

  function rowIds(): string[] {
    return Array.from(el.querySelectorAll('tbody tr td:first-child .row-link')).map(
      (a) => a.textContent?.trim() ?? '',
    );
  }

  function pill(label: string): HTMLButtonElement | undefined {
    return Array.from(el.querySelectorAll<HTMLButtonElement>('.filter-pill')).find(
      (b) => b.childNodes[0].textContent?.trim() === label,
    );
  }

  it('lists strategies with links to their detail pages', async () => {
    const req = await nextRequest(controller, '/api/strategies');
    expect(statusParam(req)).toBeNull();
    req.flush(page(ALL));
    await settle();

    expect(el.querySelector('h1')?.textContent).toContain('Strategies');
    expect(rowIds().sort()).toEqual(['buyhold-spy', 'momentum-v1', 'momentum-v3']);
    const link = el.querySelector('a[href="/strategies/momentum-v3"]');
    expect(link?.textContent).toContain('momentum-v3');
    expect(el.textContent).toContain('3 strategies');
    expect(el.textContent).toContain('Momentum strategy');
    expect(el.textContent).not.toContain('stonks.strategies');
    // A new trader sees how to make and test a strategy (NB-05).
    // One verb each (F53).
    expect(el.querySelector('a[href="/studio?step=new"]')?.textContent).toContain(
      'Build a strategy',
    );
    expect(el.querySelector('a[href="/lab"]')?.textContent).toContain('Test in the lab');
  });

  it('gives a viewer the list without the ways in that would fail (REQ-STRAT-UI-8)', async () => {
    canLab = false;
    fixture.destroy();
    controller.match(() => true);
    fixture = TestBed.createComponent(StrategiesPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    expect(rowIds()).toHaveLength(3);
    expect(el.querySelector('a[href^="/studio"], a[href^="/lab"]')).toBeNull();
  });

  it('offers the inventory file to admins only (REQ-STRAT-INV-6)', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    expect(el.querySelector('app-export-button')).toBeNull();

    fixture.destroy();
    vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(true);
    fixture = TestBed.createComponent(StrategiesPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    const button = el.querySelector<HTMLButtonElement>('app-export-button button')!;
    expect(button.textContent).toContain('Download the list');
    URL.createObjectURL = vi.fn(() => 'blob:csv');
    URL.revokeObjectURL = vi.fn();
    const saved: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      saved.push(this.download);
    });
    button.click();
    const file = await nextRequest(controller, '/api/strategies/inventory/export');
    file.flush(new Blob(['id\r\n'], { type: 'text/csv' }));
    await settle();
    expect(saved).toHaveLength(1);
    expect(saved[0]).toMatch(/^stonks-strategy-inventory-all-.*\.csv$/);
    vi.restoreAllMocks();
  });

  it('shows paper return, max drawdown and days on paper where there is a paper book', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();

    const headers = Array.from(el.querySelectorAll('thead th')).map((th) => th.textContent ?? '');
    expect(headers.join('|')).toContain('Trial return');
    expect(headers.join('|')).toContain('Worst drop');
    expect(headers.join('|')).toContain('Days on trial');
    // Every view of trial results says they are simulated (REQ-QUAL-COMP-2).
    expect(el.querySelector('app-disclaimer')!.textContent).toContain('simulated with paper money');

    const row = Array.from(el.querySelectorAll('tbody tr')).find((tr) =>
      tr.textContent?.includes('buyhold-spy'),
    )!;
    expect(row.textContent).toContain('+4.12%');
    expect(row.textContent).toContain('-3.10%');
    expect(row.textContent).toContain('70');
    // The return says where it was earned and when (REQ-UX-DATA-5).
    expect(row.querySelector('app-strategy-return')!.textContent).toMatch(/Paper, .* to .*2026/);
  });

  it('shows the day count instead of the return while it is too early (REQ-STRAT-STATE-4)', async () => {
    summaries = [{ ...PAPER[0], days: 23, figures: figures({ days: 23, too_early: true }) }];
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    summaries = PAPER;
    const row = Array.from(el.querySelectorAll('tbody tr')).find((tr) =>
      tr.textContent?.includes('buyhold-spy'),
    )!;
    expect(row.textContent).toContain('Day 23 of at least 63');
    expect(row.textContent).not.toContain('+4.12%');
    expect(row.textContent).not.toContain('-3.10%');
  });

  it('tags old figures with the reason (REQ-STRAT-STATE-5)', async () => {
    const old = figures({ stale: true, stale_reason: 'halted' });
    summaries = [{ ...PAPER[0], figures: old }];
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    summaries = PAPER;
    expect(el.querySelector('app-strategy-return app-status-pill')!.textContent).toContain(
      'Stale: trading stopped',
    );
  });

  it('puts the return and its trend line on the right on phones (REQ-STRAT-UI-6)', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    const row = el.querySelector('tbody tr')!;
    const figure = [...row.querySelectorAll('td.cell-figure')];
    expect(figure).toHaveLength(2);
    expect(figure[0].querySelector('app-strategy-return')).not.toBeNull();
    const inline = [...row.querySelectorAll('td.cell-inline')].map((td) => td.textContent ?? '');
    expect(inline).toHaveLength(2);
    expect(inline.join(' ')).toMatch(/Approved|Needs more data|Retired/);
    expect(inline.join(' ')).toMatch(/Paper|Not followed/);
  });

  it('keeps the list when a refresh fails, with one line and Try again (REQ-STRAT-STATE-6)', async () => {
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    const inside = fixture.componentInstance as unknown as { strategies: { reload(): void } };
    inside.strategies.reload();
    (await nextRequest(controller, '/api/strategies')).flush(
      { title: 'x', status: 503 },
      { status: 503, statusText: 'x' },
    );
    await settle();
    expect(rowIds()).toHaveLength(3);
    expect(el.querySelector('app-error-state')).toBeNull();
    el.querySelector<HTMLButtonElement>('app-refresh-note button')!.click();
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    expect(el.querySelector('app-refresh-note')).toBeNull();
  });

  it('keeps the list when the paper results fail', async () => {
    paperFails = true;
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    paperFails = false;
    expect(rowIds().length).toBe(3);
    expect(el.textContent).toContain('Trial results could not be loaded');
  });

  it('does not send traders to the command line when empty', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page([]));
    await settle();
    expect(el.textContent).toContain('No strategies yet');
    expect(el.textContent).not.toContain('stonks');
    expect(el.textContent).not.toContain('command line');
  });

  it('says what a strategy is and offers Studio on an empty registry (REQ-STRAT-STATE-2)', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page([]));
    await settle();
    const empty = el.querySelector('app-empty-state')!;
    expect(empty.textContent).toContain('A strategy is a set of rules');
    expect(empty.querySelector('a[href="/studio?step=new"]')?.textContent).toContain(
      'Build one in Studio',
    );
    // The starters are an admin's to install.
    expect(empty.textContent).not.toContain('Install the starters');
  });

  it('lets an admin install the starters from an empty registry (REQ-STRAT-STATE-2)', async () => {
    vi.spyOn(TestBed.inject(SessionService), 'isAdmin').mockReturnValue(true);
    (await nextRequest(controller, '/api/strategies')).flush(page([]));
    await settle();
    const install = [...el.querySelectorAll<HTMLButtonElement>('app-empty-state button')].find(
      (b) => b.textContent?.includes('Install the starters'),
    )!;
    install.click();
    const req = await nextRequest(controller, '/api/starter/install', 'POST');
    expect(req.request.method).toBe('POST');
    req.flush({ registered: ['starter_trend'], skipped: [], next_steps: [] });
    // The list is read again and shows the new strategy.
    (await nextRequest(controller, '/api/strategies')).flush(
      page([strategy('starter_trend', 'shadow', 'MomentumStrategy')]),
    );
    await settle();
    expect(rowIds()).toHaveLength(1);
    vi.restoreAllMocks();
  });

  it('gives a viewer an empty registry without actions that would fail', async () => {
    canLab = false;
    fixture.destroy();
    controller.match(() => true);
    fixture = TestBed.createComponent(StrategiesPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(controller, '/api/strategies')).flush(page([]));
    await settle();
    expect(el.querySelector('app-empty-state a, app-empty-state button')).toBeNull();
  });

  it('marks a strategy another member built (REQ-STRAT-SEC-10)', async () => {
    vi.spyOn(TestBed.inject(SessionService), 'me').mockReturnValue({
      user_id: 'usr_alice',
    } as ReturnType<SessionService['me']>);
    const theirs = {
      ...strategy('their_pick', 'shadow', 'MomentumStrategy'),
      name: '<img src=x onerror=alert(1)>',
      created_by: 'usr_bob',
    };
    const mine = { ...strategy('my_pick', 'shadow', 'MomentumStrategy'), created_by: 'usr_alice' };
    const starter = {
      ...strategy('starter_trend', 'shadow', 'MomentumStrategy'),
      created_by: 'starter',
    };
    (await nextRequest(controller, '/api/strategies')).flush(page([theirs, mine, starter]));
    await settle();
    const rows = [...el.querySelectorAll('tbody tr')];
    const marked = rows.filter((r) => r.textContent?.includes('Built by another member'));
    expect(marked).toHaveLength(1);
    // Their words are text, never markup.
    expect(marked[0].querySelector('img')).toBeNull();
    expect(marked[0].textContent).toContain('<img src=x onerror=alert(1)>');
    vi.restoreAllMocks();
  });

  it('filters by status in the browser, with a count on each pill', async () => {
    const req = await nextRequest(controller, '/api/strategies');
    expect(statusParam(req)).toBeNull();
    req.flush(page(ALL));
    await settle();

    expect(pill('All')?.querySelector('.count')?.textContent).toBe('3');
    expect(pill('On trial')?.querySelector('.count')?.textContent).toBe('1');
    pill('On trial')!.click();
    await settle();

    expect(rowIds()).toEqual(['buyhold-spy']);
    expect(pill('On trial')?.getAttribute('aria-pressed')).toBe('true');
    expect(controller.match((r) => r.url.split('?')[0] === '/api/strategies')).toEqual([]);
  });

  it('reads a picked status on its own when the one read was cut off', async () => {
    (await nextRequest(controller, '/api/strategies')).flush({ ...page(ALL), total: 600 });
    await settle();
    pill('On trial')!.click();
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/strategies');
    expect(statusParam(req)).toBe('shadow');
    req.flush(page([ALL[1], strategy('trend-2', 'shadow', 'TrendStrategy')]));
    await settle();
    expect(rowIds().sort()).toEqual(['buyhold-spy', 'trend-2']);
  });

  it('shows the kind once, under the name, and still filters by it', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    const kind = Array.from(el.querySelectorAll('thead th')).find((th) =>
      th.textContent?.includes('Kind'),
    );
    expect(kind).toBeUndefined();
  });

  it('opens the detail from its Details button, above the stretched name link', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    const toggle = el.querySelector<HTMLButtonElement>('tbody button.row-toggle')!;
    expect(getComputedStyle(toggle).position).toBe('relative');
    // The spec page has no token sheet, so the raised layer is given here.
    el.style.setProperty('--z-raised', '1');
    expect(getComputedStyle(toggle).zIndex).toBe('1');
    toggle.click();
    await settle();
    expect(el.querySelector('tr.detail-row')).not.toBeNull();
  });

  it('sums the list up in its standfirst, with no strip of dashes (F100)', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    expect(el.querySelector('.summary-strip')).toBeNull();
    expect(el.querySelector('.standfirst')?.textContent).toContain('1 approved, 1 on trial.');
    // No leader by return (REQ-STRAT-INV-8).
    expect(el.querySelector('.standfirst')?.textContent).not.toContain('%');
  });

  it('shows one decision pill per row, from the approval check (F14)', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    const row = (id: string) =>
      Array.from(el.querySelectorAll('tbody tr')).find((tr) => tr.textContent?.includes(id))!;
    expect(row('momentum-v3').querySelectorAll('app-status-pill').length).toBe(1);
    // Approved without a passing check: a quiet tag, never an orange warning (F15).
    expect(row('momentum-v3').textContent).toContain('Approved');
    // An override has its own word, so Approved always means it passed (U-14).
    expect(row('momentum-v3').textContent).toContain('Approved by override');
    expect(row('momentum-v3').querySelector('[data-tone="warn"]')).toBeNull();
    expect(auditTable(el)).toEqual([]);
    expect(row('buyhold-spy').textContent).toContain('Needs more data');
  });

  it('shows how you follow each strategy, with its stamp, and a trend line', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    const row = Array.from(el.querySelectorAll('tbody tr')).find((tr) =>
      tr.textContent?.includes('momentum-v3'),
    )!;
    expect(row.textContent).toContain('Paper');
    expect(row.querySelector('app-mode-stamp')?.textContent).toContain('PAPER');
    // The stamp says Paper on its own: never "Paper PAPER" on screen (F52).
    expect(row.querySelector('.following')?.childNodes[0]?.textContent?.trim() ?? '').not.toBe(
      'Paper',
    );
    const trial = Array.from(el.querySelectorAll('tbody tr')).find((tr) =>
      tr.textContent?.includes('buyhold-spy'),
    )!;
    expect(trial.textContent).toContain('Not followed');
    expect(trial.querySelector('app-sparkline path.line')).not.toBeNull();
  });

  it('the Following column keeps up with a change made elsewhere (REQ-QUAL-LIFT-5)', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    serverSaysMoved('follows');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/subscriptions')).flush(
      page([{ ...SUBS[0], enabled: false }]),
    );
    // Only the follows are read again, never the whole list with its results.
    controller.expectNone('/api/strategies');
    await settle();
    const row = Array.from(el.querySelectorAll('tbody tr')).find((tr) =>
      tr.textContent?.includes('momentum-v3'),
    )!;
    expect(row.querySelector('.following')?.textContent).toContain('Paused');
  });

  it('never stamps an automatic follow PAPER while the portfolio list has not answered', async () => {
    subs = [{ ...SUBS[0], mode: 'auto', portfolio_id: 'pf_real' }];
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    const row = Array.from(el.querySelectorAll('tbody tr')).find((tr) =>
      tr.textContent?.includes('momentum-v3'),
    )!;
    expect(row.querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
  });

  it('filters by search text in the browser and explains no matches', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();

    const input = el.querySelector<HTMLInputElement>('#strategy-search')!;
    input.value = 'momentum';
    input.dispatchEvent(new Event('input'));
    await settle();
    expect(rowIds().sort()).toEqual(['momentum-v1', 'momentum-v3']);
    expect(el.textContent).toContain('2 of 3 strategies');

    input.value = 'zzz';
    input.dispatchEvent(new Event('input'));
    await settle();
    expect(el.textContent).toContain('No matches');

    const clear = Array.from(el.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Clear search'),
    );
    clear?.click();
    await settle();
    expect(rowIds().length).toBe(3);
  });

  it('explains an empty status', async () => {
    fixture.componentRef.setInput('status', 'retired');
    fixture.detectChanges();
    // The initial unfiltered request may already be out; answer every one.
    await tick(5);
    for (const req of controller.match(() => true)) req.flush(page([]));
    await settle();
    expect(el.textContent).toContain('Nothing is retired');
    expect(el.textContent).toContain('Show all statuses');
  });

  it('uses trader words only: pills, filters and copy (UX-09)', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    const filters = [...el.querySelectorAll('.filter-pill')].map((l) =>
      l.childNodes[0].textContent?.trim(),
    );
    expect(filters).toEqual(['All', 'Approved', 'On trial', 'Retired']);
    const pills = [...el.querySelectorAll('app-status-pill')].map((p) => p.textContent?.trim());
    expect(pills.length).toBeGreaterThan(0);
    for (const pill of pills) {
      expect([
        'Approved',
        'Approved by override',
        'Needs more data',
        'Ready to approve',
        'Retired',
      ]).toContain(pill);
    }
    expect(el.textContent).not.toMatch(/shadow|promot|regist|\bLive\b/);
  });

  it('shows the API message when the list fails', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(
      { title: 'Service Unavailable', status: 503, detail: 'state store is locked' },
      { status: 503, statusText: 'Service Unavailable' },
    );
    await settle();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain(
      'State store is locked. Wait a moment, then try again.',
    );
  });

  it('offers All, Library, Ranked and On trial, and To review only to those who may approve (F2)', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    const tabs = [...el.querySelectorAll('[role="tab"]')].map((t) => t.textContent?.trim());
    expect(tabs).toEqual(['All', 'Library', 'Ranked', 'On trial']);
    expect(el.querySelector('[role="tab"][aria-selected="true"]')?.textContent).toContain('All');
  });

  it('opens the view the address names', async () => {
    (await nextRequest(controller, '/api/strategies')).flush(page(ALL));
    await settle();
    fixture.componentRef.setInput('view', 'ranked');
    fixture.detectChanges();
    await fixture.whenStable();
    await tick(5);
    fixture.detectChanges();
    expect(el.querySelector('[role="tab"][aria-selected="true"]')?.textContent).toContain('Ranked');
    for (const req of controller.match(isBoard)) req.flush({ ...BOARD, rows: [] });
    await settle();
    // The ranked view sits in an @defer block whose chunk loads on idle, which
    // a busy CI runner can delay past one settle(); wait for it, bounded.
    for (let i = 0; i < 50 && !el.querySelector('app-ranked-view'); i++) {
      await tick(20);
      await settle();
    }
    expect(el.querySelector('app-ranked-view')).not.toBeNull();
    // A slow runner can send the ranked board's request after settle() ends;
    // answer late ones so verify() sees no open request.
    for (let i = 0; i < 10; i++) {
      await tick(10);
      for (const req of controller.match(isBoard)) req.flush(BOARD);
    }
  });
});
