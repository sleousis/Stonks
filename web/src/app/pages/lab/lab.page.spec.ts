import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import { setTickers, submitButton, tickerChips } from '../../../testing/ticker-field';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import {
  BACKTEST_RESULT,
  CATALOG,
  LAB_RUN_VIEW,
  MOMENTUM,
  lockboxView,
} from '../../../testing/lab-fixtures';
import type {
  HaltView,
  Job,
  LabRunPartial,
  LabRunView,
  MeView,
  Page,
  UniverseView,
} from '../../api/models';
import type { ConfirmOptions } from '../../core/confirm/confirm.service';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { JOB_FETCH, JOB_POLL_MS } from '../../core/jobs/jobs.service';
import type { LabRunTrialsView } from '../../api/lab.service';
import type { JobProgressDoc } from '../../core/jobs/progress';
import { LabPage, canCancel, jobStrategy, kindLabel } from './lab.page';
import { defaultLabWindow } from './lab-requests';
import { dayBefore, fallbackLockboxStart } from './lockbox';
import { ToastService } from '../../core/notify/toast.service';
import {
  LAB_OBJECTIVES,
  LAB_TUNERS,
  SURVIVAL_TEST_CATALOG,
  SWEEP_RESULT,
} from './lab-test-fixtures';

function job(patch: Partial<Job>): Job {
  return {
    id: 'j1',
    kind: 'backtest',
    status: 'succeeded',
    progress: 1,
    created_at: '2026-09-26T10:00:00Z',
    params: { strategy: { class_path: MOMENTUM.class_path } },
    ...patch,
  };
}

const HISTORY: Record<string, Job[]> = {
  backtest: [job({ id: 'bt-1', created_at: '2026-09-26T09:00:00Z' })],
  lab_run: [
    job({
      id: 'lr-1',
      kind: 'lab_run',
      status: 'running',
      progress: 0.4,
      created_at: '2026-09-26T11:00:00Z',
    }),
  ],
  lab_sweep: [
    job({
      id: 'sw-1',
      kind: 'lab_sweep',
      created_at: '2026-09-26T08:00:00Z',
      params: { start: '2025-09-26', end: '2026-09-26', universe: ['SPY.US'] },
    }),
  ],
};

describe('LabPage', () => {
  let fixture: ComponentFixture<LabPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let posted: { url: string; body: unknown }[];
  /** Status the poller sees for each job id. */
  let jobStatus: Record<string, Job>;
  let confirmed: string[];
  let confirmOptions: ConfirmOptions[];
  /** What GET /api/lab/runs/new-lr/result returns. */
  let labRunView: LabRunView;
  /** What GET /api/lab/runs/new-lr/partial returns; null answers 409. */
  let partialView: LabRunPartial | null;
  /** What GET /api/universes lists. */
  let universes: UniverseView[];
  /** What GET /api/lab/runs/lr-1/trials returns, and how often it was read. */
  let trials: LabRunTrialsView;
  let trialReads: number;

  let created = false;
  /** What `GET /api/lab/lockbox` says, and whether `POST /api/lab/runs` refuses it. */
  let lockboxStart: string;
  let refuseLockbox: boolean;
  /** POST /api/lab/runs refuses with this 422 detail when set. */
  let refuseRun: string | null;
  /** GET /api/jobs lists nothing: a first-time trader. */
  let noHistory: boolean;

  async function create(me: MeView = TRADER, query: Record<string, string> = {}): Promise<void> {
    created = true;
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(controller, '/api/auth/me')).flush(me);
    await loading;
    fixture = TestBed.createComponent(LabPage);
    for (const [k, v] of Object.entries(query)) fixture.componentRef.setInput(k, v);
    el = fixture.nativeElement;
    fixture.detectChanges();
  }

  beforeEach(async () => {
    localStorage.removeItem('stonks.lab.view');
    localStorage.removeItem('stonks.lab.advanced');
    localStorage.removeItem('stonks.lab.last');
    created = false;
    posted = [];
    lockboxStart = fallbackLockboxStart()!;
    refuseLockbox = false;
    refuseRun = null;
    noHistory = false;
    confirmed = [];
    confirmOptions = [];
    labRunView = LAB_RUN_VIEW;
    partialView = null;
    universes = [];
    jobStatus = {};
    trials = {
      job_id: 'lr-1',
      status: 'running',
      run_id: null,
      trials: [],
      total_planned: 20,
      best_index: null,
    };
    trialReads = 0;
    TestBed.configureTestingModule({
      imports: [LabPage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideFakeChart(new FakeChartEngine()),
        // No event stream in tests: JobsService falls back to polling GET /api/jobs/{id}.
        { provide: JOB_FETCH, useValue: () => Promise.reject(new Error('no stream')) },
        { provide: JOB_POLL_MS, useValue: 1 },
      ],
    });
    const confirm = TestBed.inject(ConfirmService);
    vi.spyOn(confirm, 'confirm').mockImplementation(async (o) => {
      confirmed.push(o.title);
      confirmOptions.push(o);
      return true;
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  function respond(req: TestRequest): void {
    const url = new URL(req.request.urlWithParams, 'http://localhost');
    const path = url.pathname;
    if (req.request.method === 'POST') {
      posted.push({ url: path, body: req.request.body });
      if (path === '/api/lab/backtests')
        return req.flush(job({ id: 'new-bt', status: 'queued', progress: 0 }));
      if (path === '/api/lab/runs' && refuseLockbox)
        return req.flush(
          {
            title: 'Unprocessable',
            status: 422,
            detail: `the window reaches into the lockbox, the last 12 months from ${lockboxStart}, which lab runs and sweeps never read: end it before ${lockboxStart}, or ask an admin to open the lockbox with a reason`,
          },
          { status: 422, statusText: 'Unprocessable Entity' },
        );
      if (path === '/api/lab/runs' && refuseRun)
        return req.flush(
          { title: 'Unprocessable', status: 422, detail: refuseRun },
          { status: 422, statusText: 'Unprocessable Entity' },
        );
      if (path === '/api/lab/runs')
        return req.flush(job({ id: 'new-lr', kind: 'lab_run', status: 'queued', progress: 0 }));
      if (path === '/api/lab/runs/new-lr/register')
        return req.flush({
          ...labRunView,
          fitted_sha256: null,
          registered_strategy_id: 'mom-7',
        });
      if (path.endsWith('/cancel')) return req.flush(job({ id: 'lr-1', status: 'cancelled' }));
      throw new Error(`unexpected POST ${path}`);
    }
    switch (path) {
      case '/api/catalog/strategies':
        return req.flush(CATALOG);
      case '/api/catalog/intervals':
        return req.flush([
          { code: '1d', is_intraday: false, seconds: 86400 },
          { code: '1h', is_intraday: true, seconds: 3600 },
        ]);
      case '/api/lab/lockbox':
        return req.flush(lockboxView(lockboxStart));
      case '/api/lab/cost-models':
        return req.flush([
          { name: 'zero', description: 'No fees.', settings: {} },
          { name: 'realistic', description: 'Retail fees.', settings: {} },
        ]);
      case '/api/jobs': {
        const items = noHistory ? [] : (HISTORY[url.searchParams.get('kind') ?? ''] ?? []);
        const page: Page<Job> = { items, total: items.length, limit: 20, offset: 0 };
        return req.flush(page);
      }
      case '/api/lab/backtests/new-bt/result':
      case '/api/lab/backtests/bt-1/result':
        return req.flush(BACKTEST_RESULT);
      case '/api/lab/runs/new-lr/result':
        return req.flush(labRunView);
      case '/api/lab/survival-tests':
        return req.flush(SURVIVAL_TEST_CATALOG);
      case '/api/lab/objectives':
        return req.flush(LAB_OBJECTIVES);
      case '/api/lab/tuners':
        return req.flush(LAB_TUNERS);
      case '/api/lab/survival-presets':
        return req.flush([]);
      case '/api/universes':
        return req.flush({ items: universes, total: universes.length, limit: 200, offset: 0 });
      case '/api/starter':
        return req.flush({
          installed: false,
          strategies: [],
          universe: ['SPY.US', 'QQQ.US', 'IWM.US', 'TLT.US'],
        });
      case '/api/watchlists':
        return req.flush({ items: [], total: 0, limit: 200, offset: 0 });
      case '/api/strategies':
        return req.flush({ items: [], total: 0, limit: 200, offset: 0 });
      case '/api/lab/sweeps/sw-1/result':
        return req.flush(SWEEP_RESULT);
      case '/api/lab/runs/lr-1/trials':
        trialReads++;
        return req.flush(trials);
      case '/api/lab/runs/new-lr/partial':
        return partialView
          ? req.flush(partialView)
          : req.flush({ title: 'x', status: 409 }, { status: 409, statusText: 'Conflict' });
      case '/api/lab/runs/lr-1/result':
        return req.flush(labRunView);
    }
    const m = /^\/api\/jobs\/([^/]+)$/.exec(path);
    if (m) return req.flush(jobStatus[m[1]] ?? job({ id: m[1] }));
    throw new Error(`unexpected GET ${path}`);
  }

  async function settle(rounds = 8, hold: (path: string) => boolean = () => false): Promise<void> {
    if (!created) await create();
    for (let i = 0; i < rounds; i++) {
      controller.match((r) => !hold(r.url.split('?')[0])).forEach(respond);
      await tick(5);
      fixture.detectChanges();
    }
  }

  function input(selector: string, value: string): void {
    const node = el.querySelector<HTMLInputElement | HTMLTextAreaElement>(selector)!;
    node.value = value;
    node.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  /** Switch the form panel to Advanced (every setting). */
  /** The simple test starts folded on Buy and hold: Change, then pick (F57). */
  function pickInSimple(simple: Element, classPath: string): void {
    [...simple.querySelectorAll<HTMLButtonElement>('app-strategy-picker button')]
      .find((b) => b.textContent?.trim() === 'Change')
      ?.click();
    fixture.detectChanges();
    simple.querySelector<HTMLInputElement>(`input[value="${classPath}"]`)!.click();
    fixture.detectChanges();
  }

  /** Open the Advanced disclosure (every setting) the way a tap on its summary does. */
  function advanced(): void {
    const details = el.querySelector<HTMLDetailsElement>('details#lab-advanced')!;
    details.open = true;
    details.dispatchEvent(new Event('toggle'));
    fixture.detectChanges();
  }

  const advancedOpen = () => el.querySelector<HTMLDetailsElement>('details#lab-advanced')!.open;

  it('lists strategies grouped by idea with plain descriptions and the recent lab jobs', async () => {
    await settle();
    const groups = [...el.querySelectorAll('#lab-panel-backtest .group-label')].map((g) =>
      g.textContent!.trim(),
    );
    expect(groups).toEqual(['Yardsticks', 'Trend following', 'Add-ons for another strategy']);
    expect(el.textContent).toContain('Buys the strongest trailing returns.');
    // Plain names, never class names or ids.
    const names = [...el.querySelectorAll('#lab-panel-backtest .option .name')].map((n) =>
      n.textContent!.trim(),
    );
    expect(names).toEqual(['Buy and hold', 'Momentum', 'Economy filter']);

    const rows = [...el.querySelectorAll('app-data-table tbody tr')];
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining('Lab run'),
      expect.stringContaining('Backtest'),
      expect.stringContaining('Sweep'),
    ]);
    expect(rows[0].textContent).toContain('Momentum');
    expect(rows[0].textContent).toContain('Cancel');
    expect(rows[1].textContent).not.toContain('Cancel');
    // LAB-UI-4: research, never a PAPER or LIVE stamp or the brass of real money.
    expect(el.querySelector('app-mode-stamp')).toBeNull();
    expect(el.querySelector('.btn-live, .live, [data-mode="live"]')).toBeNull();
  });

  it('opens on what a first test needs, every other field one disclosure away (ux-ease flow 4)', async () => {
    await settle();
    const simple = el.querySelector('#lab-simple')!;
    expect(el.querySelector('#lab-form-title')!.textContent!.trim()).toBe('Test a strategy');
    expect(advancedOpen()).toBe(false);
    expect(el.querySelector('#lab-view-simple')).toBeNull();
    // Strategy search first, inline, then the basket, the defaults and Test it.
    expect(simple.querySelector('app-strategy-picker input.search')).not.toBeNull();
    expect(simple.querySelector('.steps')).toBeNull();
    // Two years that end the day before the lockbox (REQ-LAB-DATA-12).
    const w = defaultLabWindow();
    expect(simple.querySelector('.defaults')!.textContent!.trim()).toBe(
      `Quick tests on ${w.start} to ${w.end}, daily.`,
    );
    expect(simple.querySelector('#st-lockbox')).toBeNull();
    expect(simple.textContent).toContain('Usually under a minute.');
    expect(simple.textContent).toContain('Nothing trades and nothing goes on trial.');
    // No dates, quant settings or test jargon outside Advanced.
    for (const id of ['#st-start', '#st-interval', '#lr-seed', '#lr-tuner', '#bt-tickers-input'])
      expect(simple.querySelector(id)).toBeNull();
    const outside = [...el.querySelectorAll('.form-panel > :not(#lab-advanced)')]
      .map((n) => n.textContent)
      .join(' ');
    expect(outside).not.toMatch(/\bPSR\b|\bMCPT\b|p-value/);
    expect(el.querySelector('#lab-advanced > summary')!.textContent).toContain(
      'Advanced: tests, window, hypothesis, search settings',
    );
  });

  it('a simple test runs the Quick tests with default settings and never goes on trial', async () => {
    await settle();
    const simple = el.querySelector('#lab-simple')!;
    // It starts on the yardstick, Buy and hold, picked in the open list.
    expect(simple.querySelector('app-strategy-picker .option.selected .name')?.textContent).toBe(
      'Buy and hold',
    );
    submitButton(simple).click();
    await settle(2);
    expect(posted).toEqual([]);
    expect(simple.textContent).not.toContain('Pick a strategy.');
    expect(simple.textContent).toContain('Enter at least one ticker.');

    // Two fields changed: the strategy, one tap in the list, and the tickers.
    simple.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    setTickers(fixture, 'st-tickers', ['SPY.US']);
    jobStatus['new-lr'] = job({ id: 'new-lr', kind: 'lab_run', status: 'queued', progress: 0 });
    submitButton(simple).click();
    await settle(3, (path) => path === '/api/jobs/new-lr');
    expect(confirmed).toEqual([]);
    expect(posted[0]).toMatchObject({
      url: '/api/lab/runs',
      body: { preset: 'quick', universe: ['SPY.US'], interval: '1d', tuner: 'random' },
    });
    const body = posted[0].body as Record<string, unknown>;
    expect(body['register_if_passes']).toBeUndefined();
    expect(body['register_strategy']).toBeUndefined();
    // REQ-LAB-DATA-12: the default window ends the day before the lockbox.
    expect(body['end']).toBe(dayBefore(fallbackLockboxStart()!));
    expect(body['start']).toBe(defaultLabWindow().start);
    // The page's polite live region says "Test started"; the live progress
    // block keeps its own region for step changes. Neither reads the percentage.
    const live = el.querySelectorAll('.result-panel .panel-body > [aria-live]');
    expect(live).toHaveLength(1);
    expect(live[0].getAttribute('aria-live')).toBe('polite');
    expect(live[0].textContent!.trim()).toBe('Test started');
    for (const region of Array.from(el.querySelectorAll('.result-panel [aria-live]'))) {
      expect(region.getAttribute('aria-live')).toBe('polite');
      expect(region.textContent).not.toMatch(/\d+\s*%/);
    }
    expect(el.querySelector('.result-panel .job')!.textContent).toContain('usually under a minute');
    // The inputs are remembered in this browser for the next visit.
    expect(JSON.parse(localStorage.getItem('stonks.lab.last')!)).toMatchObject({
      classPath: MOMENTUM.class_path,
      tickers: 'SPY.US',
      suite: 'quick',
      ...defaultLabWindow(),
    });

    jobStatus['new-lr'] = job({ id: 'new-lr', kind: 'lab_run', status: 'succeeded' });
    await settle(12);
    // A plain verdict under the result; focus lands on its heading.
    expect(el.querySelector('app-lab-run-result .plain')!.textContent).toContain(
      'Did not hold up.',
    );
    expect(document.activeElement?.id).toBe('lab-verdict');
    expect(live[0].textContent!.trim()).toMatch(/^Did not hold up\. It failed 1 of 3/);
    expect(live[0].textContent).not.toContain('%');
  });

  it('says a kept window reaches into the lockbox before sending, with a one-click fix (REQ-LAB-DATA-12)', async () => {
    const today = new Date().toISOString().slice(0, 10);
    localStorage.setItem(
      'stonks.lab.last',
      JSON.stringify({
        classPath: MOMENTUM.class_path,
        tickers: 'AAA.US',
        start: '2024-01-02',
        end: today,
      }),
    );
    await settle();
    const simple = el.querySelector('#lab-simple')!;
    expect(simple.querySelector('#st-lockbox')!.textContent).toContain(
      `This window reaches into the lockbox: the last 12 months from ${lockboxStart}.`,
    );
    // Only admins see the reason field.
    expect(simple.querySelector('#st-lockbox-reason')).toBeNull();
    submitButton(simple).click();
    await settle(2);
    expect(posted).toEqual([]);
    const fix = simple.querySelector<HTMLButtonElement>('#st-lockbox-fix')!;
    expect(fix.textContent?.trim()).toBe(`End on ${dayBefore(lockboxStart)}`);
    fix.click();
    fixture.detectChanges();
    expect(simple.querySelector('#st-lockbox')).toBeNull();
    jobStatus['new-lr'] = job({ id: 'new-lr', kind: 'lab_run', status: 'succeeded' });
    submitButton(simple).click();
    await settle(12);
    expect(posted[0].body).toMatchObject({ start: '2024-01-02', end: dayBefore(lockboxStart) });
  });

  it('shows a lockbox refusal by the window, not as a toast, and the fix gets the run accepted', async () => {
    localStorage.setItem(
      'stonks.lab.last',
      JSON.stringify({ classPath: MOMENTUM.class_path, tickers: 'AAA.US' }),
    );
    await settle();
    const error = vi.spyOn(TestBed.inject(ToastService), 'error');
    const simple = el.querySelector('#lab-simple')!;
    const sent = defaultLabWindow().end;
    // The server's lockbox moved since the page loaded: it now starts a month earlier.
    refuseLockbox = true;
    const earlier = new Date(`${lockboxStart}T00:00:00Z`);
    earlier.setUTCMonth(earlier.getUTCMonth() - 1);
    lockboxStart = earlier.toISOString().slice(0, 10);
    submitButton(simple).click();
    await settle(4);
    expect(posted[0].body).toMatchObject({ end: sent });
    expect(error).not.toHaveBeenCalled();
    expect(simple.querySelector('#st-lockbox')!.textContent).toContain('reaches into the lockbox');
    const fix = simple.querySelector<HTMLButtonElement>('#st-lockbox-fix')!;
    expect(fix.textContent?.trim()).toBe(`End on ${dayBefore(lockboxStart)}`);
    fix.click();
    refuseLockbox = false;
    fixture.detectChanges();
    jobStatus['new-lr'] = job({ id: 'new-lr', kind: 'lab_run', status: 'succeeded' });
    submitButton(simple).click();
    await settle(12);
    expect(posted[1].body).toMatchObject({ end: dayBefore(lockboxStart) });
  });

  it('starts from the inputs remembered in this browser', async () => {
    localStorage.setItem(
      'stonks.lab.last',
      JSON.stringify({ classPath: MOMENTUM.class_path, tickers: 'AAA.US', suite: 'promotion' }),
    );
    await settle();
    const simple = el.querySelector('#lab-simple')!;
    expect(simple.querySelector('app-strategy-picker .option.selected .name')?.textContent).toBe(
      'Momentum',
    );
    expect(tickerChips(el, 'st-tickers')).toEqual(['AAA.US']);
    const w = defaultLabWindow();
    expect(simple.querySelector('.defaults')!.textContent!.trim()).toBe(
      `Full tests on ${w.start} to ${w.end}, daily.`,
    );
    expect(simple.textContent).toContain('Usually a few minutes.');
  });

  it('a crashed run reads as one plain sentence, with no raw details for a trader (R02)', async () => {
    await settle();
    const simple = el.querySelector('#lab-simple')!;
    pickInSimple(simple, MOMENTUM.class_path);
    setTickers(fixture, 'st-tickers', ['SPY.US']);
    jobStatus['new-lr'] = job({
      id: 'new-lr',
      kind: 'lab_run',
      status: 'failed',
      error: "TypeError: cannot pickle '_thread.lock' object",
    });
    submitButton(simple).click();
    await settle(12);
    const failure = el.querySelector('.job-error')!;
    expect(failure.querySelector('p')!.textContent).toContain(
      'The test stopped because of a problem on our side.',
    );
    expect(failure.querySelector('details')).toBeNull();
    expect(failure.textContent).not.toContain('pickle');
    // The simple test records the strategy's idea as its hypothesis.
    expect((posted[0].body as Record<string, unknown>)['hypothesis']).toBe(
      'Buys the strongest trailing returns.',
    );
  });

  it('an admin sees the raw error of a crashed run under Details (R02)', async () => {
    await create({ ...TRADER, role: 'admin' });
    await settle();
    const simple = el.querySelector('#lab-simple')!;
    pickInSimple(simple, MOMENTUM.class_path);
    setTickers(fixture, 'st-tickers', ['SPY.US']);
    jobStatus['new-lr'] = job({
      id: 'new-lr',
      kind: 'lab_run',
      status: 'failed',
      error: 'The job stopped because of a problem on our side.',
      error_detail: "TypeError: cannot pickle '_thread.lock' object",
    });
    submitButton(simple).click();
    await settle(12);
    const failure = el.querySelector('.job-error')!;
    expect(failure.querySelector('p')!.textContent).toContain(
      'The job stopped because of a problem on our side.',
    );
    expect(failure.querySelector('details summary')!.textContent!.trim()).toBe('Details');
    expect(failure.querySelector('details code')!.textContent).toContain('cannot pickle');
  });

  it('remembers Advanced open in this browser', async () => {
    await settle();
    advanced();
    expect(advancedOpen()).toBe(true);
    expect(localStorage.getItem('stonks.lab.advanced')).toBe('open');
  });

  it('startBacktest calls the API without ConfirmService, follows it and renders the result (UX-29)', async () => {
    await settle();
    advanced();
    const radio = el.querySelector<HTMLInputElement>(
      `#lab-panel-backtest input[value="${MOMENTUM.class_path}"]`,
    )!;
    radio.click();
    fixture.detectChanges();
    expect(el.querySelector('#bt-param-lookback_days')).not.toBeNull();

    setTickers(fixture, 'bt-tickers', ['AAPL.US', 'MSFT.US']);
    input('#bt-param-lookback_days', '30');
    jobStatus['new-bt'] = job({ id: 'new-bt', status: 'succeeded' });
    submitButton(el, '#lab-panel-backtest ').click();
    await settle(12);

    expect(confirmed).toEqual([]);
    expect(posted[0]).toMatchObject({
      url: '/api/lab/backtests',
      body: {
        strategy: {
          class_path: MOMENTUM.class_path,
          params: expect.objectContaining({ lookback_days: 30 }),
        },
        universe: ['AAPL.US', 'MSFT.US'],
        interval: '1d',
      },
    });
    const result = el.querySelector('app-backtest-result');
    expect(result?.textContent).toContain('+4.20%');
  });

  it('blocks an incomplete backtest and says what to fix', async () => {
    await settle();
    advanced();
    submitButton(el, '#lab-panel-backtest ').click();
    await settle(2);
    expect(posted).toEqual([]);
    expect(el.querySelector('#lab-panel-backtest')!.textContent).toContain('Pick a strategy.');
    expect(el.textContent).toContain('Enter at least one ticker.');
  });

  function pickSuite(label: string): void {
    const suite = [...el.querySelectorAll<HTMLLabelElement>('#lab-panel-lab_run label.suite')].find(
      (l) => l.querySelector('.suite-name')!.textContent!.trim() === label,
    )!;
    suite.querySelector('input')!.click();
    fixture.detectChanges();
  }

  async function openLabRunForm(): Promise<void> {
    await settle();
    advanced();
    el.querySelector<HTMLButtonElement>('#lab-tab-lab_run')!.click();
    fixture.detectChanges();
    el.querySelector<HTMLInputElement>(
      `#lab-panel-lab_run input[value="${MOMENTUM.class_path}"]`,
    )!.click();
    setTickers(fixture, 'lr-tickers', ['SPY.US']);
  }

  function submitLabRun(): void {
    submitButton(el, '#lab-panel-lab_run ').click();
    fixture.detectChanges();
  }

  it('starts a standard-preset run with rolling retests and advanced test options', async () => {
    await openLabRunForm();
    pickSuite('Standard');
    expect(el.querySelector('#lab-panel-lab_run .suite.chosen')?.textContent).toContain(
      'rolling retests',
    );
    input('#lr-wf-splits', '3');

    // An out-of-range option blocks the run and shows its error next to the field.
    input('#lr-opt-deflated_sharpe-min_dsr', '0.5');
    submitLabRun();
    await settle(2);
    expect(posted).toEqual([]);
    const details = el.querySelector<HTMLDetailsElement>('#lab-panel-lab_run details.advanced')!;
    expect(details.open).toBe(true);
    expect(el.querySelector('#lr-opt-deflated_sharpe-min_dsr-hint')?.textContent).toContain(
      'Must be at least 0.8 and at most 0.99.',
    );

    input('#lr-opt-deflated_sharpe-min_dsr', '0.9');
    jobStatus['new-lr'] = job({ id: 'new-lr', kind: 'lab_run', status: 'succeeded' });
    submitLabRun();
    await settle(12);

    expect(posted[0]).toMatchObject({
      url: '/api/lab/runs',
      body: {
        preset: 'standard',
        walk_forward: { n_splits: 3, metric: 'sharpe' },
        test_options: { deflated_sharpe: { min_dsr: 0.9 } },
      },
    });
    const body = posted[0].body as Record<string, unknown>;
    expect(body['survival_tests']).toBeUndefined();
    expect(body['register_strategy']).toBeUndefined();
    expect(el.querySelectorAll('app-lab-run-result .test').length).toBe(3);
  });

  it('puts it on trial only if the run passes, and asks for a hypothesis first', async () => {
    await openLabRunForm();
    const register = el.querySelector<HTMLInputElement>('#lr-register')!;
    expect(register.closest('label')!.textContent).toContain('Put it on trial if it passes');
    register.click();
    fixture.detectChanges();
    // Registering switches the quick suite to promotion, as the API does.
    expect(el.querySelector('#lab-panel-lab_run .suite.chosen .suite-name')?.textContent).toContain(
      'Full',
    );

    submitLabRun();
    await settle(2);
    expect(posted).toEqual([]);
    expect(el.textContent).toContain('Say why it should make money before it goes on trial.');

    const hypothesis = el.querySelector<HTMLTextAreaElement>('#lr-hypothesis')!;
    hypothesis.value = 'Slow money chases recent winners for months.';
    hypothesis.dispatchEvent(new Event('input'));
    const premortem = el.querySelector<HTMLTextAreaElement>('#lr-premortem')!;
    premortem.value = 'A crash reverses every winner at once.';
    premortem.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    jobStatus['new-lr'] = job({ id: 'new-lr', kind: 'lab_run', status: 'succeeded' });
    submitLabRun();
    await settle(12);

    // A plain confirmation: a trial places no real orders, so no typed words.
    expect(confirmed).toEqual(['Put Momentum on trial if it passes?']);
    expect(confirmOptions[0].typedConfirmation).toBeUndefined();
    expect(posted[0].body).toMatchObject({
      preset: 'promotion',
      register_if_passes: true,
      hypothesis: 'Slow money chases recent winners for months.',
    });
    expect((posted[0].body as Record<string, unknown>)['register_strategy']).toBeUndefined();
  });

  it('starts a plain lab run without asking', async () => {
    await openLabRunForm();
    jobStatus['new-lr'] = job({ id: 'new-lr', kind: 'lab_run', status: 'succeeded' });
    submitLabRun();
    await settle(12);
    expect(confirmed).toEqual([]);
    expect(posted[0].url).toBe('/api/lab/runs');
  });

  describe('next step after a lab run (UX-22)', () => {
    async function finishRun(view: LabRunView): Promise<void> {
      labRunView = view;
      await openLabRunForm();
      jobStatus['new-lr'] = job({ id: 'new-lr', kind: 'lab_run', status: 'succeeded' });
      submitLabRun();
      await settle(12);
    }

    it('a passing run goes on trial with one press and no new run (REQ-LAB-XAREA-7)', async () => {
      await finishRun({
        ...LAB_RUN_VIEW,
        verdict: 'pass',
        registered_strategy_id: null,
        fitted_sha256: 'abc',
      });
      const buttons = [...el.querySelectorAll<HTMLButtonElement>('.next-step button')];
      expect(buttons.map((b) => b.textContent!.trim())).toEqual(['Put it on trial']);
      const before = posted.length;
      buttons[0].click();
      await settle(4);
      expect(posted.slice(before).map((p) => p.url)).toEqual(['/api/lab/runs/new-lr/register']);
      const links = [...el.querySelectorAll<HTMLAnchorElement>('.next-step a')];
      expect(links.map((a) => a.getAttribute('href'))).toEqual([
        '/strategies/mom-7',
        '/strategies/mom-7#follow-title',
      ]);
    });

    it('a failed run names its failed test and offers no register step (REQ-LAB-XAREA-7)', async () => {
      await finishRun(LAB_RUN_VIEW);
      expect(el.querySelector('.plain-verdict')!.textContent).toContain('Rolling retest');
      expect(el.querySelector('.next-step')!.textContent).not.toContain('on trial');
    });

    it('a stopped run shows what it finished and never a verdict (REQ-LAB-STATE-2)', async () => {
      partialView = {
        job_id: 'new-lr',
        run_id: 'lab_9',
        status: 'cancelled',
        reason: null,
        has_verdict: false,
        stages: [
          { key: 'data', label: 'Loading data', state: 'done' },
          { key: 'tuning', label: 'Tuning', state: 'stopped', done: 7, total: 20 },
          { key: 'survival', label: 'Robustness tests', state: 'not_reached' },
        ],
        n_trials_run: 7,
        n_trials_class: 140,
        trials: { ...trials, run_id: 'lab_9', status: 'cancelled' },
      };
      await openLabRunForm();
      jobStatus['new-lr'] = job({ id: 'new-lr', kind: 'lab_run', status: 'cancelled' });
      const focused = document.activeElement;
      submitLabRun();
      await settle(12);
      const left = el.querySelector('app-lab-partial-result')!;
      expect(left.querySelector('h3')!.textContent).toBe('Stopped before the verdict');
      expect(left.textContent).toContain('It was cancelled.');
      expect([...left.querySelectorAll('.stages li')].map((n) => n.textContent!.trim())).toEqual([
        'Loading dataFinished',
        'TuningStopped here, 7 of 20',
        'Robustness testsNot reached',
      ]);
      expect(left.textContent).toContain('140');
      expect(left.querySelector('a[href="/lab/ledger/lab_9"]')).not.toBeNull();
      expect(el.querySelector('app-lab-run-result')).toBeNull();
      expect(left.textContent).not.toMatch(/Held up|Did not hold up/);
      // REQ-LAB-UI-11: said in the one live region, with focus left alone.
      const said = el.querySelector('.result-panel [aria-live="polite"]')!.textContent!;
      expect(said).toContain('The test was cancelled. Stopped before the verdict.');
      expect(document.activeElement).toBe(focused);
    });

    it('passed, unregistered result renders a next step', async () => {
      await finishRun({ ...LAB_RUN_VIEW, verdict: 'pass', registered_strategy_id: null });
      const next = el.querySelector('.next-step')!;
      // The verdict is said once, in the result: the next step is only what to do.
      expect(next.textContent).toContain('written before the run. Run it again');
      expect(next.textContent).not.toContain('It passed.');
      const start = [...next.querySelectorAll<HTMLButtonElement>('button')].find(
        (b) => b.textContent!.trim() === 'Fill in the form',
      )!;
      // Somewhere else first, to see the re-run switch back to the lab run form.
      el.querySelector<HTMLButtonElement>('#lab-tab-backtest')!.click();
      fixture.detectChanges();
      start.click();
      await settle(2);
      expect(el.querySelector('#lab-panel-lab_run')!.hasAttribute('hidden')).toBe(false);
      expect(el.querySelector<HTMLInputElement>('#lr-register')!.checked).toBe(true);
      expect(tickerChips(el, 'lr-tickers')).toEqual(['SPY.US']);
      expect(
        el.querySelector<HTMLInputElement>(
          '#lab-panel-lab_run input[name="lr-suite"][value="promotion"]',
        )!.checked,
      ).toBe(true);
    });

    it('a failed run says what failed and offers a prefilled re-run', async () => {
      await finishRun(LAB_RUN_VIEW);
      const next = el.querySelector('.next-step')!;
      // The verdict and the failed tests lead; what to do comes after them (ux-ease flow 4).
      const order = [
        ...el.querySelectorAll('app-lab-run-result .plain-verdict, .survival, .next-step'),
      ].map((n) => n.classList[0]);
      expect(order).toEqual(['plain', 'survival', 'next-step']);
      expect(next.textContent).toContain('Change the window, tickers or tests');
      expect(next.textContent).not.toContain('It failed');
      [...next.querySelectorAll<HTMLButtonElement>('button')]
        .find((b) => b.textContent!.includes('Change and run again'))!
        .click();
      await settle(2);
      expect(el.querySelector<HTMLInputElement>('#lr-register')!.checked).toBe(false);
      expect(tickerChips(el, 'lr-tickers')).toEqual(['SPY.US']);
    });

    it('a run that started paper trading links to the strategy and to Follow', async () => {
      await finishRun({ ...LAB_RUN_VIEW, verdict: 'pass', registered_strategy_id: 'mom-7' });
      expect(el.querySelector('.next-step')!.textContent).toContain('It passed and is on trial');
      // A passed run: the next step sits right under the verdict.
      expect(el.querySelector('.plain-verdict')!.nextElementSibling?.classList).toContain(
        'next-step',
      );
      const links = [...el.querySelectorAll<HTMLAnchorElement>('.next-step a')];
      expect(links.map((a) => a.textContent!.trim())).toEqual(['Open strategy', 'Follow']);
      expect(links[0].getAttribute('href')).toBe('/strategies/mom-7');
      expect(links[1].getAttribute('href')).toBe('/strategies/mom-7#follow-title');
    });
  });

  it('opens the lab run form on the suite from ?preset=promotion (UX-28)', async () => {
    await create(TRADER, { preset: 'promotion' });
    await settle();
    expect(advancedOpen()).toBe(true);
    expect(el.querySelector('#lab-panel-lab_run')!.hasAttribute('hidden')).toBe(false);
    expect(
      el.querySelector<HTMLInputElement>(
        '#lab-panel-lab_run input[name="lr-suite"][value="promotion"]',
      )!.checked,
    ).toBe(true);
  });

  it('opens the lab run form on the universe from ?universe= (17.9)', async () => {
    universes = [
      { id: 'us-big', name: 'US large caps', kind: 'rule', spec: {} },
      { id: 'mine', name: 'Mine', kind: 'list', spec: {} },
    ];
    await create(TRADER, { universe: 'us-big' });
    await settle();
    // The simple test starts on it too.
    expect(el.querySelector<HTMLSelectElement>('#lab-simple select#st-universe')!.value).toBe(
      'us-big',
    );
    expect(el.querySelector('#lab-panel-lab_run')!.hasAttribute('hidden')).toBe(false);
    const picker = el.querySelector<HTMLSelectElement>('#lab-panel-lab_run select#lr-universe')!;
    expect(picker.value).toBe('us-big');
  });

  it('a stale result load never clears the newer job spinner (UX-62)', async () => {
    const held = (path: string) =>
      path === '/api/lab/backtests/bt-1/result' || path === '/api/lab/sweeps/sw-1/result';
    await settle(8, held);
    const rows = [...el.querySelectorAll('app-data-table tbody tr')];
    const openRow = (text: string) =>
      rows
        .find((r) => r.textContent!.includes(text))!
        .querySelector<HTMLButtonElement>('button')!
        .click();
    openRow('Backtest');
    await settle(8, held);
    const a = controller.match('/api/lab/backtests/bt-1/result');
    expect(a).toHaveLength(1);
    openRow('Sweep');
    await settle(8, held);
    const b = controller.match('/api/lab/sweeps/sw-1/result');
    expect(b).toHaveLength(1);
    // A resolves after opening B: B still shows loading.
    a[0].flush(BACKTEST_RESULT);
    await settle(2, held);
    expect(el.querySelector('.result-panel app-loading-state')).not.toBeNull();
    expect(el.querySelector('app-backtest-result')).toBeNull();
    b[0].flush(SWEEP_RESULT);
    await settle(2, held);
    expect(el.querySelector('.result-panel app-loading-state')).toBeNull();
    expect(el.querySelector('app-sweep-result')).not.toBeNull();
  });

  it('opens a finished job from history and cancels a running lab run', async () => {
    await settle();
    const rows = [...el.querySelectorAll('app-data-table tbody tr')];
    rows[1].querySelector<HTMLButtonElement>('button')!.click();
    await settle();
    expect(el.querySelector('app-backtest-result')).not.toBeNull();

    const cancel = [...rows[0].querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent!.includes('Cancel'),
    )!;
    cancel.click();
    await settle();
    expect(confirmed.at(-1)).toBe('Cancel this lab run?');
    expect(posted.at(-1)?.url).toBe('/api/jobs/lr-1/cancel');
  });

  /** A lab run tuning with `done` of 20 trials finished. */
  function tuning(done: number): Job {
    const tree: JobProgressDoc = {
      root: {
        key: 'job',
        label: 'Lab run',
        status: 'running',
        done: 0,
        children: [
          { key: 'data', label: 'Loading data', status: 'done', done: 0, weight: 2 },
          {
            key: 'tuning',
            label: 'Tuning',
            status: 'running',
            done,
            total: 20,
            unit: 'trial',
            weight: 45,
          },
          { key: 'survival', label: 'Robustness tests', status: 'pending', done: 0, weight: 44 },
        ],
      },
      fraction: 0.1 + done / 100,
      active_path: [{ key: 'tuning', label: 'Tuning', done, total: 20, unit: 'trial' }],
      updated_at: new Date().toISOString(),
      alive_at: new Date().toISOString(),
    };
    return job({
      id: 'lr-1',
      kind: 'lab_run',
      status: 'running',
      progress: tree.fraction,
      progress_tree: tree,
      cancellable: true,
    } as Partial<Job>);
  }

  it('names the Follow button of a running job with its visible text (axe label-content-name-mismatch)', async () => {
    jobStatus['lr-1'] = tuning(0);
    await settle();
    const rows = [...el.querySelectorAll('app-data-table tbody tr')];
    const follow = [...rows[0].querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent!.includes('Follow'),
    )!;
    // The strategy and when, never the job's id (REQ-UX-COPY-1, usability U-25).
    expect(follow.getAttribute('aria-label')).toMatch(
      /^Follow lab run of Momentum, 2026-09-26 \d\d:\d\d$/,
    );
  });

  it('follows a running lab run live, with its steps and the trials so far', async () => {
    jobStatus['lr-1'] = tuning(0);
    await settle();
    const rows = [...el.querySelectorAll('app-data-table tbody tr')];
    [...rows[0].querySelectorAll<HTMLButtonElement>('button')]
      .find((b) => b.textContent!.includes('Follow'))!
      .click();
    await settle();

    const live = el.querySelector('.result-panel app-live-progress')!;
    expect(live.textContent).toContain('Tuning: 0 of 20 trials');
    expect(live.querySelector('.job-line button')!.textContent!.trim()).toBe('Stop this run');
    const trialsSection = el.querySelector('[aria-labelledby="lab-trials-title"]')!;
    expect(trialsSection.textContent).toContain(
      'No trial has finished yet. The first one usually takes the longest.',
    );
    const reads = trialReads;

    trials = {
      job_id: 'lr-1',
      status: 'running',
      run_id: 'lab_1',
      trials: [
        { trial_index: 0, params: { lookback: 20 }, score: 0.8, status: 'ok' },
        { trial_index: 1, params: { lookback: 60 }, score: 1.4, status: 'ok' },
      ],
      total_planned: 20,
      best_index: 1,
      objective: 'sharpe',
      objective_label: 'Sharpe',
      parameters: [],
      tuned: ['lookback'],
      fixed: {},
    };
    jobStatus['lr-1'] = tuning(2);
    await settle();
    expect(trialReads).toBeGreaterThan(reads);
    expect(live.textContent).toContain('Tuning: 2 of 20 trials');
    const trialRows = [...trialsSection.querySelectorAll('tbody tr.trial')];
    expect(trialRows).toHaveLength(2);
    // best first: trial 2, with its tuned setting in its own column
    expect(trialRows[0].textContent).toContain('Trial 2');
    expect(trialRows[0].textContent).toContain('Best so far');
    expect(trialRows[0].querySelector('td.c-set')!.textContent).toContain('60');
    // The table reloads when the tuning count moves, never on its own timer.
    const settled = trialReads;
    await settle();
    expect(trialReads).toBe(settled);

    jobStatus['lr-1'] = job({ id: 'lr-1', kind: 'lab_run', status: 'succeeded' });
    await settle();
    expect(el.querySelector('app-lab-run-result')).not.toBeNull();
  });

  it('keeps the full step tree closed on a followed lab run (owner, PR 98)', async () => {
    jobStatus['lr-1'] = tuning(3);
    await settle();
    const rows = [...el.querySelectorAll('app-data-table tbody tr')];
    [...rows[0].querySelectorAll<HTMLButtonElement>('button')]
      .find((b) => b.textContent!.includes('Follow'))!
      .click();
    await settle();
    const live = el.querySelector('.result-panel app-live-progress')!;
    const toggle = [...live.querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent!.includes('Show all steps'),
    )!;
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(live.querySelector('.tree')).toBeNull();
    // Only the active path shows: the pending step is not listed.
    expect(live.textContent).not.toContain('Robustness tests');
    jobStatus['lr-1'] = job({ id: 'lr-1', kind: 'lab_run', status: 'succeeded' });
    await settle();
  });

  it('follows the job from a link (?job=), as the top bar opens it', async () => {
    jobStatus['lr-1'] = tuning(4);
    await create(TRADER, { job: 'lr-1' });
    await settle();
    const live = el.querySelector('.result-panel app-live-progress')!;
    expect(live).not.toBeNull();
    expect(live.textContent).toContain('Tuning: 4 of 20 trials');
    jobStatus['lr-1'] = job({ id: 'lr-1', kind: 'lab_run', status: 'succeeded' });
    await settle();
  });

  it('ignores a linked job the lab page cannot show', async () => {
    jobStatus['in-1'] = job({ id: 'in-1', kind: 'ingest', status: 'running', progress: 0.2 });
    await create(TRADER, { job: 'in-1' });
    await settle();
    expect(el.querySelector('.result-panel app-live-progress')).toBeNull();
  });

  it('opens a sweep from history and shows its rows best first', async () => {
    await settle();
    const row = [...el.querySelectorAll('app-data-table tbody tr')].find((r) =>
      r.textContent!.includes('Sweep'),
    )!;
    expect(row.textContent).toContain('All strategies');
    row.querySelector<HTMLButtonElement>('button')!.click();
    await settle();
    const names = [...el.querySelectorAll('app-sweep-result tbody tr .name')].map((n) =>
      n.textContent!.trim(),
    );
    expect(names).toEqual(['Momentum', 'Buy and hold', 'Economy filter']);
    expect(el.querySelector('app-sweep-result')!.textContent).toContain('Not available');
  });

  it('shows a viewer a short page with no form, saying lab runs need the trader role (REQ-LAB-ROLE-7)', async () => {
    await create({ ...TRADER, role: 'viewer', scopes: ['read'] });
    await settle();
    expect(el.querySelector('#lab-viewer-title')!.textContent).toContain(
      'Lab runs need the Trader role',
    );
    expect(el.querySelector('.viewer-panel .permission-note')?.textContent).toContain(
      'This needs the Trader role. Ask an admin to give it to you.',
    );
    // No form controls: no form, field, tab or run button, and no job table to cancel from.
    expect(el.querySelector('form, input, select, textarea, [role="tab"]')).toBeNull();
    expect(el.querySelector('#lab-simple, #lab-advanced, app-data-table, app-lab-nav')).toBeNull();
    expect(posted).toEqual([]);
  });

  it('says the tickers and window go to the shared Lab history before they are typed (REQ-LAB-ROLE-9)', async () => {
    await settle();
    const simple = el.querySelector('#lab-simple')!;
    const note = simple.querySelector('app-shared-history-note')!;
    expect(note.textContent).toContain('Every trader here can read this run in the Lab history');
    const field = simple.querySelector('app-window-fields')!;
    expect(note.compareDocumentPosition(field) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('a run that failed on missing prices offers Fetch data first, the same run with ensure_data (REQ-LAB-UI-10)', async () => {
    await settle();
    const simple = el.querySelector('#lab-simple')!;
    pickInSimple(simple, MOMENTUM.class_path);
    setTickers(fixture, 'st-tickers', ['SPY.US']);
    jobStatus['new-lr'] = job({
      id: 'new-lr',
      kind: 'lab_run',
      status: 'failed',
      error:
        'lab preflight failed:\n- [no_data] no 1d bars for any of SPY.US between 2024-01-01 and 2025-01-01: ingest prices first (stonks ingest prices)',
    });
    submitButton(simple).click();
    await settle(12);
    const fix = el.querySelector('.preflight-fix')!;
    expect(fix.textContent).toContain('Some prices this test needs are missing.');
    const fetch = [...fix.querySelectorAll('button')].find((b) =>
      b.textContent!.includes('Fetch data first'),
    )!;
    jobStatus['new-lr'] = job({ id: 'new-lr', kind: 'lab_run', status: 'queued', progress: 0 });
    fetch.click();
    await settle(3, (path) => path === '/api/jobs/new-lr');
    expect(posted).toHaveLength(2);
    expect(posted[1].body).toMatchObject({ universe: ['SPY.US'], ensure_data: true });
    expect((posted[0].body as Record<string, unknown>)['ensure_data']).toBeUndefined();
    expect(el.querySelector('.preflight-fix')).toBeNull();
    // The fetched run failing the same way offers no second fetch.
    jobStatus['new-lr'] = job({
      id: 'new-lr',
      kind: 'lab_run',
      status: 'failed',
      error: 'lab preflight failed:\n- [no_data] no 1d bars for any of SPY.US',
    });
    await settle(12);
    expect(el.querySelector('.job-error')).not.toBeNull();
    expect(el.querySelector('.preflight-fix')).toBeNull();
  });

  it('a run refused for prices the lake lacks offers Fetch data first too (REQ-LAB-UI-10)', async () => {
    await settle();
    const simple = el.querySelector('#lab-simple')!;
    setTickers(fixture, 'st-tickers', ['SPY.US']);
    refuseRun =
      'the lake has no priced 1d bars for these tickers between 2024-01-01 and 2025-01-01: ingest prices for the window first, or turn on ensure_data to fetch them';
    submitButton(simple).click();
    await settle(4);
    expect(el.querySelector('.preflight-fix button')!.textContent).toContain('Fetch data first');
  });

  it('a run whose universe is gone links to Universes (REQ-LAB-UI-10)', async () => {
    await settle();
    const simple = el.querySelector('#lab-simple')!;
    setTickers(fixture, 'st-tickers', ['SPY.US']);
    jobStatus['new-lr'] = job({
      id: 'new-lr',
      kind: 'lab_run',
      status: 'failed',
      error:
        "lab preflight failed:\n- [unknown_universe] unknown universe 'gone': it has no universe_membership rows",
    });
    submitButton(simple).click();
    await settle(12);
    const fix = el.querySelector('.preflight-fix')!;
    expect(fix.textContent).toContain('The universe this test uses is gone or has no members.');
    expect(fix.querySelector('a[href="/universes"]')!.textContent).toContain('Open Universes');
    expect(fix.querySelector('button')).toBeNull();
  });

  it('an empty history says what a lab run is and starts a first test in one tap (REQ-LAB-UI-9)', async () => {
    noHistory = true;
    await settle();
    const empty = [...el.querySelectorAll('app-empty-state')].find((e) =>
      e.textContent!.includes('No runs yet'),
    )!;
    expect(empty.textContent).toContain('A lab run tests a strategy on past prices');
    expect(empty.textContent).toContain('Buy and hold on SPY.US, QQQ.US, IWM.US and 1 more');
    jobStatus['new-lr'] = job({ id: 'new-lr', kind: 'lab_run', status: 'queued', progress: 0 });
    empty.querySelector<HTMLButtonElement>('app-starter-run button')!.click();
    await settle(3, (path) => path === '/api/jobs/new-lr');
    expect(posted[0]).toMatchObject({
      url: '/api/lab/runs',
      body: {
        preset: 'quick',
        interval: '1d',
        universe: ['SPY.US', 'QQQ.US', 'IWM.US', 'TLT.US'],
        end: dayBefore(fallbackLockboxStart()!),
      },
    });
    expect((posted[0].body as Record<string, unknown>)['register_if_passes']).toBeUndefined();
    jobStatus['new-lr'] = job({ id: 'new-lr', kind: 'lab_run', status: 'succeeded' });
    await settle(12);
  });

  it('a halt never reads as stopping research: the page says lab tests still run (REQ-LAB-XAREA-6)', async () => {
    await settle();
    expect(el.querySelector('.halt-aside')).toBeNull();
    TestBed.inject(HaltStateService).add({
      id: 9,
      kind: 'kill',
      scope: 'global',
      portfolio_id: null,
      user_id: null,
      halt: 'all',
      active: true,
    } as HaltView);
    fixture.detectChanges();
    expect(el.querySelector('.halt-aside')!.textContent).toContain(
      'Trading is stopped, but research is not',
    );
    // The forms stay as they were: no halt note, and Test it still starts a run.
    expect(el.querySelector('app-halt-note')).toBeNull();
    expect(submitButton(el.querySelector('#lab-simple')!)).not.toBeNull();
  });

  it('knows which jobs can be cancelled and names their strategy', async () => {
    await settle();
    expect(canCancel('lab_run', 'running')).toBe(true);
    expect(canCancel('backtest', 'running')).toBe(false);
    expect(canCancel('backtest', 'queued')).toBe(true);
    expect(canCancel('lab_run', 'succeeded')).toBe(false);
    expect(jobStrategy({ params: { strategy: { strategy_id: 'mom-3' } } })).toBe('mom-3');
    expect(jobStrategy({ params: { strategy: { strategy_id: 'momentum_3fa9c21b' } } })).toBe(
      'Momentum 3fa9',
    );
    expect(
      jobStrategy(
        { params: { strategy: { class_path: 'a.b:EWMACTrend' } } },
        new Map([['a.b:EWMACTrend', 'Moving average trend']]),
      ),
    ).toBe('Moving average trend');
    expect(jobStrategy({ params: {} })).toBe('–');
    expect(jobStrategy({ params: { start: 'x', strategies: ['a:B', 'c:D'] } })).toBe(
      '2 strategies',
    );
    expect(kindLabel('signal_ic')).toBe('Signal check');
  });
});
