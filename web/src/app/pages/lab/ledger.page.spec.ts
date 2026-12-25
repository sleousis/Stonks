import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { nextRequest, tick } from '../../../testing/http';
import { CATALOG, MOMENTUM, lockboxView } from '../../../testing/lab-fixtures';
import { TRADER } from '../../../testing/auth-fixtures';
import type { LedgerRunDetail, LedgerRunView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { LedgerRunPage, searchName } from './ledger-run.page';
import { LedgerPage, className, scoreText } from './ledger.page';
import { LAB_OBJECTIVES } from './lab-test-fixtures';

function run(i: number, over: Partial<LedgerRunView> = {}): LedgerRunView {
  return {
    id: `lab_${i}`,
    strategy_class: MOMENTUM.class_path,
    hypothesis: 'Trends persist for a few weeks.',
    premortem: 'It stops working when trends vanish.',
    tuner: 'random',
    objective: 'sharpe',
    budget: 20,
    seed: 0,
    started_at: '2026-09-25T10:00:00Z',
    finished_at: '2026-09-25T10:05:00Z',
    verdict: 'fail',
    n_trials: 20,
    n_trials_class: 140,
    n_failed: 2,
    robustness: 'did_not_survive',
    trials_ran: 18,
    trials_errored: 2,
    best_score: 0.8123,
    universe_id: null,
    tickers: 2,
    interval: '1d',
    start: '2025-10-01',
    end: '2026-04-01',
    ...over,
  };
}

describe('ledger helpers', () => {
  it('names classes, scores and parameters in plain words', () => {
    expect(className('a.b.momentum:Momentum')).toBe('Momentum');
    expect(scoreText(null)).toBe('–');
    expect(scoreText(0.8123)).toBe('0.81');
    expect(searchName('random')).toBe('Random');
    expect(searchName('optuna')).toBe('Bayesian');
  });
});

describe('LedgerPage', () => {
  let fixture: ComponentFixture<LedgerPage>;
  let http: HttpTestingController;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(LedgerPage);
    el = fixture.nativeElement;
  });

  afterEach(() => http.verify());

  it('lists runs from the server a page at a time and links each run', async () => {
    fixture.detectChanges();
    (await nextRequest(http, '/api/catalog/strategies')).flush(CATALOG);
    const req = await nextRequest(http, '/api/lab/ledger');
    expect(req.request.urlWithParams).toContain('limit=50');
    expect(req.request.urlWithParams).toContain('offset=0');
    expect(req.request.urlWithParams).not.toContain('strategy_class');
    req.flush({
      items: [run(1), run(2, { verdict: null, robustness: 'running' })],
      total: 60,
      limit: 50,
      offset: 0,
    });
    await settle();
    await labelsFrom(http, fixture);
    expect(el.textContent).toContain('60 runs');
    expect(el.querySelector('app-research-only')!.textContent).toContain('Simulated research');
    expect(el.textContent).toContain('0.81');
    // The idea waits behind Details; the score names its objective.
    expect(el.querySelector('tbody')?.textContent).not.toContain('Trends persist for a few weeks.');
    el.querySelector<HTMLButtonElement>('button.row-toggle')!.click();
    fixture.detectChanges();
    expect(el.querySelector('tr.detail-row')?.textContent).toContain(
      'Trends persist for a few weeks.',
    );
    const score = [...el.querySelectorAll('thead th')].find((th) =>
      th.textContent?.includes('Best score'),
    )!;
    expect(score.querySelector('.th-sub')?.textContent?.trim()).toBeTruthy();
    // The run's status is its robustness, in the Lab's words.
    expect(el.textContent).toContain('Did not hold up');
    expect(el.textContent).toContain('Running');
    expect(el.querySelector('a[href="/lab/ledger/lab_1"]')).not.toBeNull();
    expect(el.textContent).toContain('more likely a good result is luck');
    expect(el.querySelector('nav[aria-label="Lab screens"] a[href="/lab/ledger"]')).not.toBeNull();
    // Errors shows by default on desktop, as before the Columns picker.
    const headers = [...el.querySelectorAll('thead th')].map((th) => th.textContent ?? '');
    expect(headers.some((h) => h.includes('Errors'))).toBe(true);
  });

  it('filters by the strategy in the URL', async () => {
    fixture.componentRef.setInput('strategy', MOMENTUM.class_path);
    fixture.detectChanges();
    (await nextRequest(http, '/api/catalog/strategies')).flush(CATALOG);
    const req = await nextRequest(http, '/api/lab/ledger');
    expect(req.request.urlWithParams).toContain('strategy_class=');
    req.flush({ items: [], total: 0, limit: 50, offset: 0 });
    await settle();
    http.match('/api/lab/objectives').forEach((r) => r.flush([]));
    expect(el.textContent).toContain('No runs of this strategy yet');
  });
});

/** Answer the objective labels the page asks for, then redraw. */
describe('LedgerPage for a first-time trader (REQ-LAB-UI-9)', () => {
  it('says what a lab run is and starts a first test in one tap, then follows it in the Lab', async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const http = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await loading;
    const router = TestBed.inject(Router);
    const navigate = vi.spyOn(router, 'navigate').mockResolvedValue(true);
    const fixture = TestBed.createComponent(LedgerPage);
    const el: HTMLElement = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/catalog/strategies')).flush(CATALOG);
    (await nextRequest(http, '/api/lab/ledger')).flush({
      items: [],
      total: 0,
      limit: 25,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    http.match('/api/lab/lockbox').forEach((r) => r.flush(lockboxView()));
    (await nextRequest(http, '/api/starter')).flush({
      installed: true,
      strategies: [],
      universe: ['SPY.US', 'TLT.US'],
    });
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    await labelsFrom(http, fixture);
    const empty = el.querySelector('app-empty-state')!;
    expect(empty.textContent).toContain('No lab runs yet');
    expect(empty.textContent).toContain('A lab run tests a strategy on past prices');
    expect(empty.textContent).toContain('Buy and hold on SPY.US, TLT.US, with the Quick tests.');
    expect(empty.querySelector('a[href="/lab"]')).not.toBeNull();

    empty.querySelector<HTMLButtonElement>('app-starter-run button')!.click();
    const post = await nextRequest(http, '/api/lab/runs', 'POST');
    expect(post.request.method).toBe('POST');
    expect(post.request.body).toMatchObject({
      preset: 'quick',
      universe: ['SPY.US', 'TLT.US'],
      interval: '1d',
    });
    post.flush({
      id: 'lr-9',
      kind: 'lab_run',
      status: 'queued',
      progress: 0,
      created_at: '2026-09-26T10:00:00Z',
      params: {},
    });
    await tick();
    expect(navigate).toHaveBeenCalledWith(['/lab'], { queryParams: { job: 'lr-9' } });
    http.match('/api/lab/lockbox').forEach((r) => r.flush(lockboxView()));
    http.verify();
  });

  it('offers no first test to a filtered empty list or to someone who cannot run one', async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const http = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush({
      ...TRADER,
      role: 'viewer',
      scopes: ['read'],
    });
    await loading;
    const fixture = TestBed.createComponent(LedgerPage);
    fixture.detectChanges();
    (await nextRequest(http, '/api/catalog/strategies')).flush(CATALOG);
    (await nextRequest(http, '/api/lab/ledger')).flush({
      items: [],
      total: 0,
      limit: 25,
      offset: 0,
    });
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    http.match('/api/lab/lockbox').forEach((r) => r.flush(lockboxView()));
    await labelsFrom(http, fixture);
    expect(fixture.nativeElement.querySelector('app-starter-run .starter button')).toBeNull();
    // The hidden first test names the role it needs (REQ-UX-ROLE-10).
    const note = fixture.nativeElement.querySelector('app-starter-run app-permission-note');
    expect(note?.textContent).toContain('Run a first test');
    http.verify();
  });
});

async function labelsFrom(
  http: HttpTestingController,
  fixture: ComponentFixture<unknown>,
): Promise<void> {
  http.match('/api/lab/objectives').forEach((r) => r.flush(LAB_OBJECTIVES));
  await tick();
  fixture.detectChanges();
}

describe('LedgerRunPage', () => {
  it('says when the data was read and labels a stale run with its last check', async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(LedgerRunPage);
    fixture.componentRef.setInput('runId', 'lab_3');
    fixture.detectChanges();
    const detail: LedgerRunDetail = {
      ...run(3, {
        data_read_at: '2026-04-02T08:30:00Z',
        stale: true,
        last_verified_at: '2026-12-01T06:00:00Z',
      }),
      trials: [],
    };
    (await nextRequest(http, '/api/lab/ledger/lab_3')).flush(detail);
    (await nextRequest(http, '/api/catalog/strategies')).flush(CATALOG);
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    const el: HTMLElement = fixture.nativeElement;
    expect(el.textContent).toContain('2025-10-01 to 2026-04-01, 1d bars, read on 2026-04-02');
    const note = el.querySelector('.stale-note')!;
    expect(note.textContent).toContain('Stale since the check on 2026-12-01');
    expect(note.querySelector('a')!.getAttribute('href')).toBe('/lab/verify?target=lab_3');
    await labelsFrom(http, fixture);
    http.verify();
  });

  it('shows the idea, the data and every trial, with the class count explained', async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(LedgerRunPage);
    fixture.componentRef.setInput('runId', 'lab_1');
    fixture.detectChanges();
    const detail: LedgerRunDetail = {
      ...run(1, { universe_id: 'sp500', tickers: 500 }),
      n_trials_class: 140,
      tuned: ['lookback_days'],
      timing: {
        reading: 12,
        scoring: 71,
        orders: 2,
        filling: 1,
        reporting: 3,
        other: 0,
        total: 89,
        slowest: 'scoring',
      },
      trials: [
        {
          trial_index: 0,
          params: { lookback_days: 20 },
          score: 0.5,
          n_bars: 120,
          status: 'ok',
          outcome: 'ran',
        },
        {
          trial_index: 1,
          params: { lookback_days: 60 },
          score: null,
          n_bars: null,
          status: 'failed',
          outcome: 'error',
        },
      ],
    };
    (await nextRequest(http, '/api/lab/ledger/lab_1')).flush(detail);
    (await nextRequest(http, '/api/catalog/strategies')).flush(CATALOG);
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('.tiles')!.textContent).toContain('140');
    expect(el.textContent).toContain('the sp500 universe (500 tickers), 2025-10-01 to 2026-04-01');
    // the setting the search varied gets its own column
    expect(el.querySelector('thead')!.textContent).toContain('Lookback days');
    // "Trial" is kept for On trial: here they are settings tried, and each one Ran.
    const ran = [...el.querySelectorAll('tbody td.c-outcome')].map((c) => c.textContent!.trim());
    expect(ran).toEqual(['Done', 'Error']);
    expect(el.textContent).not.toMatch(/\btrials?\b/i);
    expect(el.textContent).toContain('Random search, up to 20 settings');
    // a slow run names its slowest part (REQ-LEAD-SPEED-6)
    expect(el.textContent).toContain('Most time went to scoring: 71 s of 89 s of work.');
    expect(el.textContent).not.toContain('seed');
    expect([...el.querySelectorAll('thead th')].map((t) => t.textContent!.trim())).toContain('Ran');
    expect(el.textContent).toContain('It stops working when trends vanish.');
    expect(el.querySelector('a.back')?.getAttribute('href')).toBe('/lab/ledger');
    // The run is the page title: its strategy and when it started.
    expect(el.querySelector('h1')!.textContent).toContain(', ');
    expect(el.querySelector('h1')!.textContent).not.toBe('Lab');
    expect(el.querySelector('app-export-button')).not.toBeNull();
    await labelsFrom(http, fixture);
    expect(el.querySelector('.tiles')!.textContent).toContain('Sharpe');
    http.verify();
  });

  it('says in plain words why a crashed run failed, and falls back to the catalog idea', async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(LedgerRunPage);
    fixture.componentRef.setInput('runId', 'lab_2');
    fixture.detectChanges();
    const detail: LedgerRunDetail = {
      ...run(2, { robustness: 'error', verdict: 'error', hypothesis: null, premortem: null }),
      n_trials_class: 3,
      trials: [],
    };
    (await nextRequest(http, '/api/lab/ledger/lab_2')).flush(detail);
    (await nextRequest(http, '/api/catalog/strategies')).flush(CATALOG);
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('.failed-reason')!.textContent).toContain(
      'The test stopped because of a problem on our side.',
    );
    expect(el.textContent).toContain('Buys the strongest trailing returns.');
    expect(el.textContent).not.toContain('None written');
    expect(el.textContent).not.toContain('Premortem');
    await labelsFrom(http, fixture);
    http.verify();
  });

  for (const admin of [true, false]) {
    it(`shows the raw error of a failed run under Details ${admin ? 'to an admin' : 'to admins only'}`, async () => {
      TestBed.configureTestingModule({
        providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
      });
      Object.assign(TestBed.inject(SessionService), { isAdmin: signal(admin) });
      const http = TestBed.inject(HttpTestingController);
      const fixture = TestBed.createComponent(LedgerRunPage);
      fixture.componentRef.setInput('runId', 'lab_2');
      fixture.detectChanges();
      const detail: LedgerRunDetail = {
        ...run(2, {
          robustness: 'error',
          verdict: 'error',
          error: 'The run stopped because of a problem on our side.',
          // The server sends the raw error to admins only.
          error_detail: admin ? "TypeError: cannot pickle '_thread.lock' object" : null,
        }),
        n_trials_class: 3,
        trials: [],
      };
      (await nextRequest(http, '/api/lab/ledger/lab_2')).flush(detail);
      (await nextRequest(http, '/api/catalog/strategies')).flush(CATALOG);
      for (let i = 0; i < 3; i++) {
        await tick();
        fixture.detectChanges();
      }
      const el: HTMLElement = fixture.nativeElement;
      const reason = el.querySelector('.failed-reason')!;
      expect(reason.textContent).toContain('The run stopped because of a problem on our side.');
      if (admin) {
        expect(reason.querySelector('details summary')!.textContent!.trim()).toBe('Details');
        expect(reason.querySelector('details code')!.textContent).toContain('cannot pickle');
      } else {
        expect(reason.querySelector('details')).toBeNull();
        expect(el.textContent).not.toContain('pickle');
      }
      await labelsFrom(http, fixture);
      http.verify();
    });
  }

  it('says a stopped run has no verdict, and that its figures are hypothetical (REQ-LAB-STATE-2, UI-5)', async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(LedgerRunPage);
    fixture.componentRef.setInput('runId', 'lab_2');
    fixture.detectChanges();
    const detail: LedgerRunDetail = {
      ...run(2, { robustness: 'stopped', verdict: 'error' }),
      trials: [],
      outcome: null,
    };
    for (let i = 0; i < 4; i++) {
      await tick();
      for (const req of http.match(() => true)) {
        if (req.request.url.endsWith('/lab_2')) req.flush(detail);
        else if (req.request.url.includes('/catalog/strategies')) req.flush(CATALOG);
        else req.flush(LAB_OBJECTIVES);
      }
      fixture.detectChanges();
    }
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.stopped')?.textContent).toContain('Stopped before the verdict.');
    expect(el.querySelector('.failed-reason')).toBeNull();
    expect(el.querySelector('app-research-only')?.textContent).toContain('hypothetical');
    expect(el.textContent).toContain('140');
  });

  it('shows a loading state until the run arrives (REQ-LAB-STATE-1)', async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(LedgerRunPage);
    fixture.componentRef.setInput('runId', 'lab_1');
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('app-loading-state')?.textContent).toContain('Loading the run');
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(el.querySelector('app-empty-state')).toBeNull();
    expect(el.querySelector('app-export-button')).toBeNull();

    const detail: LedgerRunDetail = { ...run(1), trials: [], outcome: null };
    for (let i = 0; i < 4; i++) {
      await tick();
      for (const req of http.match(() => true)) {
        if (req.request.url.endsWith('/lab_1')) req.flush(detail);
        else if (req.request.url.includes('/catalog/strategies')) req.flush(CATALOG);
        else req.flush(LAB_OBJECTIVES);
      }
      fixture.detectChanges();
    }
    expect(el.querySelector('app-loading-state')).toBeNull();
    expect(el.textContent).toContain(run(1).hypothesis!);
  });

  it('says a missing run is gone, links back and offers no export', async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(LedgerRunPage);
    fixture.componentRef.setInput('runId', 'nope');
    fixture.detectChanges();
    (await nextRequest(http, '/api/lab/ledger/nope')).flush(
      { title: 'Not found', status: 404, detail: "no lab run 'nope' in the trial ledger" },
      { status: 404, statusText: 'Not Found' },
    );
    http.match('/api/catalog/strategies').forEach((r) => r.flush(CATALOG));
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    const el: HTMLElement = fixture.nativeElement;
    expect(el.textContent).toContain('No such lab run');
    expect(el.textContent).not.toContain('trial ledger');
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(el.querySelector('app-export-button')).toBeNull();
    expect(el.querySelector('a.btn[href="/lab/ledger"]')).not.toBeNull();
    expect(el.querySelector('h1')!.textContent!.trim()).toBe('Lab');
    http.match(() => true).forEach((r) => r.flush([]));
  });

  it('hides a raw error from a trader even if one arrives', async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    Object.assign(TestBed.inject(SessionService), { isAdmin: signal(false) });
    const http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(LedgerRunPage);
    fixture.componentRef.setInput('runId', 'lab_2');
    fixture.detectChanges();
    const detail: LedgerRunDetail = {
      ...run(2, { robustness: 'error', verdict: 'error', error_detail: 'RuntimeError: kaboom' }),
      n_trials_class: 3,
      trials: [],
    };
    (await nextRequest(http, '/api/lab/ledger/lab_2')).flush(detail);
    (await nextRequest(http, '/api/catalog/strategies')).flush(CATALOG);
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('.failed-reason details')).toBeNull();
    expect(el.textContent).not.toContain('kaboom');
    await labelsFrom(http, fixture);
    http.verify();
  });
});
