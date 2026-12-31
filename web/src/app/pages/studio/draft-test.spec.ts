import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type {
  BacktestResult,
  CostModelPreset,
  DraftJobs,
  FlowChecksView,
  Job,
  LabRunView,
} from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { SessionService } from '../../core/auth/session.service';
import { type JobHandle, JobsService } from '../../core/jobs/jobs.service';
import { ToastService } from '../../core/notify/toast.service';
import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import { setTickers, tickerChips } from '../../../testing/ticker-field';
import { nextRequest, tick } from '../../../testing/http';
import { flowSummary } from '../../../testing/flow-fixtures';
import { RSI_TEMPLATE_SPEC, makeDraft } from '../../../testing/studio-fixtures';
import { defaultLabWindow, defaultWindow } from '../lab/lab-requests';
import { dayBefore, fallbackLockboxStart } from '../lab/lockbox';
import { formatDate } from '../../core/format/format';
import { DraftTest, quickTestWords } from './draft-test';
import { FlowWhy } from './flow/flow-why';
import { toDoc } from './rule-spec';

const PRESETS: CostModelPreset[] = [
  { name: 'zero', description: 'No costs.', settings: {} },
  {
    name: 'realistic',
    description: 'Spread and fees by asset class.',
    settings: {
      default: { half_spread_bps: 2, fee_bps: 1, fee_flat: 0 },
      asset_classes: { crypto: { half_spread_bps: 5, fee_bps: 10, fee_flat: 0 } },
      impact_bps: 0,
    },
  },
  { name: 'ibkr_tiered', description: 'IBKR Pro Tiered commissions.', settings: {} },
  { name: 'ibkr_fixed', description: 'IBKR Pro Fixed commissions.', settings: {} },
];

const RESULT: BacktestResult = {
  strategy_id: 'rule',
  start: '2026-01-02',
  end: '2026-03-31',
  interval: '1d',
  equity: [
    { timestamp: '2026-01-02T00:00:00Z', value: 10_000 },
    { timestamp: '2026-01-05T00:00:00Z', value: 11_000 },
    { timestamp: '2026-01-06T00:00:00Z', value: 9_900 },
  ],
  final_return: -0.01,
  cagr: -0.04,
  sharpe: 0.35,
  max_drawdown: -0.1,
  profit_factor: 1.2,
  data_as_of: '2026-01-06',
};

const LAB: LabRunView = {
  class_path: 'stonks.strategies.rule_based:RuleStrategy',
  best_params: {},
  best_score: 0.8,
  registered_strategy_id: null,
  verdict: 'fail',
  survival_reports: [
    { test_id: 'oos', passed: true, notes: 'Holds OOS', metrics: { sharpe: 0.7 } },
    { test_id: 'period_stability', passed: false, notes: 'Unstable', metrics: {} },
  ],
};

const HYPOTHESIS = 'Forced sellers overshoot, then the price comes back.';

function job(id: string, result: unknown): Job {
  return {
    id,
    kind: 'backtest',
    status: 'succeeded',
    progress: 1,
    params: {},
    created_at: '2026-09-26T10:00:00Z',
    result,
  };
}

/** A job handle that has already finished with `status`. */
function finishedHandle(jobId: string, status: 'succeeded' | 'failed' = 'succeeded'): JobHandle {
  const event = { job_id: jobId, status, progress: 1 } as const;
  return {
    jobId,
    event: signal(event),
    status: signal(status),
    progress: signal(1),
    message: signal('done'),
    error: signal(null),
    errorDetail: signal(null),
    done: signal(true),
    finished: Promise.resolve(event),
    stop: () => undefined,
  };
}

const labAllowed = signal(true);
const admin = signal(false);
/** The server's lockbox start in these tests: the default, 12 months back. */
const LOCKBOX_START = fallbackLockboxStart()!;
const REFUSAL = `the window reaches into the lockbox, the last 12 months from ${LOCKBOX_START}, which lab runs and sweeps never read: end it before ${LOCKBOX_START}, or ask an admin to open the lockbox with a reason`;

describe('quickTestWords', () => {
  it('counts the months as the verdict does, and is silent when all years are there', () => {
    const over = (start: string, end: string) => ({
      ...RESULT,
      equity: [
        { timestamp: `${start}T00:00:00Z`, value: 1 },
        { timestamp: `${end}T00:00:00Z`, value: 1 },
      ],
    });
    // By hand: 4 March to 30 December 2026 is 301 days, 301 / 30.44 = 9.9 months.
    const short = quickTestWords({ names: 1, years: 5 }, over('2026-03-04', '2026-12-30'));
    expect(short).toContain('Quick test of 1 stock from');
    expect(short).toContain('Months tested: 10.');
    expect(short).toContain('asks for 5 years');
    const whole = quickTestWords({ names: 3, years: 5 }, over('2021-12-30', '2026-12-30'));
    expect(whole).toContain('Months tested: 60.');
    expect(whole).not.toContain('asks for');
  });
});

describe('DraftTest', () => {
  let fixture: ComponentFixture<DraftTest>;
  let controller: HttpTestingController;
  let chart: FakeChartEngine;
  let el: HTMLElement;
  let track: ReturnType<typeof vi.fn>;
  let jobs: DraftJobs;

  beforeEach(async () => {
    jobs = { backtest: null, lab_run: null };
    chart = new FakeChartEngine();
    track = vi.fn((id: string) => finishedHandle(id));
    TestBed.configureTestingModule({
      imports: [DraftTest],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideFakeChart(chart),
        provideRouter([]),
        { provide: JobsService, useValue: { track } },
        FlowWhy,
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockImplementation(() => labAllowed());
    vi.spyOn(session, 'isAdmin').mockImplementation(() => admin());
    vi.spyOn(session, 'whyNot').mockImplementation(() =>
      labAllowed() ? null : 'Traders and admins only.',
    );
    fixture = TestBed.createComponent(DraftTest);
    fixture.componentRef.setInput('draft', makeDraft());
    fixture.componentRef.setInput('specTickers', ['AAPL.US']);
    fixture.componentRef.setInput('hypothesis', HYPOTHESIS);
    fixture.detectChanges();
    el = fixture.nativeElement;
    (await nextRequest(controller, '/api/studio/drafts/draft_abc123/jobs')).flush(jobs);
    (await nextRequest(controller, '/api/lab/lockbox')).flush({
      months: 12,
      start: LOCKBOX_START,
      openings: [],
    });
    (await nextRequest(controller, '/api/lab/cost-models')).flush(PRESETS);
    (await nextRequest(controller, '/api/lab/survival-presets')).flush([
      { name: 'quick', tests: ['oos', 'lookahead', 'period_stability'], options: {} },
      { name: 'promotion', tests: ['oos', 'lookahead', 'walk_forward', 'mcpt'], options: {} },
    ]);
    await settle();
  });

  afterEach(() => {
    labAllowed.set(true);
    admin.set(false);
    // The compare section loads its list: draft-compare.spec.ts covers it.
    controller.match((r) => r.method === 'GET' && r.url.includes('/backtests?'));
    controller.match((r) => r.method === 'GET' && r.url.endsWith('/checks'));
    controller.match((r) => r.method === 'GET' && r.url.endsWith('/studio/blocks'));
    // The final check reads its own state: final-check.spec.ts covers it.
    controller.match((r) => r.url.startsWith('/api/studio/drafts/') && r.url.endsWith('/lockbox'));
    controller.verify();
  });

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(5);
      fixture.detectChanges();
    }
  }

  function set(selector: string, value: string, event = 'change'): void {
    const input = el.querySelector(selector) as HTMLInputElement;
    input.value = value;
    input.dispatchEvent(new Event(event));
    fixture.detectChanges();
  }

  function buttonNamed(text: string): HTMLButtonElement {
    const b = [...el.querySelectorAll('button')].find((x) => x.textContent?.trim() === text);
    if (!b) throw new Error(`no button ${text}`);
    return b;
  }

  it('runs a backtest with the chosen window and cost preset, then shows results', async () => {
    const ensureSaved = vi.fn().mockResolvedValue(true);
    fixture.componentRef.setInput('ensureSaved', ensureSaved);
    setTickers(fixture, 't-tickers', ['AAPL.US', 'MSFT.US']);
    set('#t-start', '2026-01-01');
    set('#t-end', '2026-03-31');
    set('#t-cost', 'realistic');

    buttonNamed('Run backtest').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/backtests', 'POST');
    expect(ensureSaved).toHaveBeenCalled();
    expect(req.request.body).toEqual({
      universe: ['AAPL.US', 'MSFT.US'],
      start: '2026-01-01',
      end: '2026-03-31',
      interval: '1d',
      initial_cash: 10000,
      rebalance_every_bars: 1,
      cost_model: 'realistic',
    });
    req.flush({ ...job('job_bt', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_bt')).flush(job('job_bt', RESULT));
    await settle();

    expect(track).toHaveBeenCalledWith('job_bt', expect.anything());
    expect(el.querySelector('app-backtest-result')).not.toBeNull();
    const text = el.textContent ?? '';
    expect(text).toContain('-1.00%');
    expect(text).toContain('0.35');
    expect(text).toContain('-10.00%');
    const series = chart.last ?? [];
    expect(series.map((s) => s.id)).toEqual(['equity', 'drawdown']);
    expect(series[0].points[0]).toEqual({ time: '2026-01-02', value: 10_000 });
    expect(series[1].points[2].value).toBeCloseTo(-0.1);
  });

  it('runs a quick test, follows it at once and says what it covered (REQ-FLOW-TEST-1)', async () => {
    const ensureSaved = vi.fn().mockResolvedValue(true);
    fixture.componentRef.setInput('ensureSaved', ensureSaved);
    buttonNamed('Run a quick test').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/quick-test', 'POST');
    expect(ensureSaved).toHaveBeenCalled();
    expect(req.request.body).toEqual({});
    req.flush({
      ...job('job_q', null),
      status: 'queued',
      progress: 0,
      params: { quick: { names: 20, own: ['AAPL.US'], years: 5 } },
    });
    await tick(5);
    // The progress line shows as soon as the server took the test.
    expect(track).toHaveBeenCalledWith('job_q', expect.anything());
    (await nextRequest(controller, '/api/jobs/job_q')).flush(job('job_q', RESULT));
    await settle();
    const text = el.textContent ?? '';
    // The days really tested, never the five years asked for (U-17).
    expect(text).toContain(
      `Quick test of 20 stocks from ${formatDate('2026-01-02')} to ${formatDate('2026-01-06')}.`,
    );
    expect(text).toContain('It asks for 5 years, but the stored prices cover less.');
    expect(text).toContain('You chose AAPL.US.');
    expect(text).toContain('it never counts as a lab run or a trial');
  });

  it('names the tickers with too little history before the test ends (REQ-STRAT-CAT-16)', async () => {
    const pending = new Promise<never>(() => undefined);
    track.mockImplementation((id: string) => ({
      ...finishedHandle(id),
      done: signal(false),
      status: signal('running'),
      finished: pending,
    }));
    buttonNamed('Run a quick test').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/quick-test', 'POST');
    req.flush({
      ...job('job_q', null),
      status: 'running',
      params: {
        quick: { names: 20, own: [], years: 5 },
        short_history: {
          required: 200,
          interval: '1d',
          start: '2024-01-02',
          end: '2025-12-31',
          never: ['NEW.US'],
          n_never: 1,
          late: ['A.US', 'B.US'],
          n_late: 4,
        },
      },
    });
    await tick();
    fixture.detectChanges();
    const note = el.querySelector('app-short-history-note')!;
    expect(note.textContent).toContain(
      'Too little history to trade at all: NEW.US. Candles the rules need by 2025-12-31: 200.',
    );
    expect(note.textContent).toContain('A.US, B.US and 2 more');
  });

  it('never shows the quick test of the draft opened before', async () => {
    buttonNamed('Run a quick test').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/quick-test', 'POST');
    req.flush({
      ...job('job_q', null),
      status: 'queued',
      progress: 0,
      params: { quick: { names: 20, own: [], years: 5 } },
    });
    await tick(5);
    (await nextRequest(controller, '/api/jobs/job_q')).flush(job('job_q', RESULT));
    await settle();
    expect(el.textContent).toContain('Quick test of 20 stocks');
    fixture.componentRef.setInput('draft', { ...fixture.componentInstance.draft(), id: 'other' });
    await settle();
    expect(el.textContent).not.toContain('Quick test of 20 stocks');
    for (const left of controller.match((r) => r.url.includes('/drafts/other/'))) {
      left.flush(null, { status: 404, statusText: 'Not Found' });
    }
    await settle();
  });

  it('explains the trades of a test from before the last change too (REQ-FLOW-TRACE-2)', async () => {
    fixture.componentRef.setInput('spec', toDoc(RSI_TEMPLATE_SPEC));
    fixture.detectChanges();
    buttonNamed('Run a quick test').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/quick-test', 'POST');
    req.flush({ ...job('job_q', null), status: 'queued', progress: 0 });
    await tick(5);
    (await nextRequest(controller, '/api/jobs/job_q')).flush(
      job('job_q', { ...RESULT, trade_count: 43, summary: flowSummary() }),
    );
    await settle();
    fixture.componentRef.setInput('spec', {
      ...toDoc(RSI_TEMPLATE_SPEC),
      exit_when_entry_false: true,
    });
    await settle();
    expect(el.textContent).toContain('This result is about the rules before your last change.');
    let tab = '';
    fixture.componentInstance.goTo.subscribe((to) => (tab = to));
    el.querySelector<HTMLButtonElement>('.trades .why')!.click();
    expect(TestBed.inject(FlowWhy).asked()).toEqual({
      test: 'job_q',
      ticker: 'T0.US',
      bought: flowSummary().trades[0].bought,
    });
    expect(tab).toBe('build');
  });

  it('says why in words when the backtest made no trades (NB-07)', async () => {
    buttonNamed('Run backtest').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/backtests', 'POST');
    req.flush({ ...job('job_bt', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_bt')).flush(
      job('job_bt', { ...RESULT, trade_count: 0 }),
    );
    await settle();
    expect(el.querySelector('app-backtest-result')).toBeNull();
    expect(el.textContent).toContain(
      'No trades: the buy rule was never true on these tickers and dates.',
    );
  });

  it('starts from the starter funds when the draft names no tickers (NB-07)', async () => {
    fixture.componentRef.setInput('specTickers', null);
    fixture.detectChanges();
    expect(tickerChips(el, 't-tickers')).toContain('SPY.US');
    expect(el.textContent).toContain('A small starter set of funds');
    // Costs, candle size and how often it decides sit under More options.
    expect(el.querySelector('details.more #t-cost')).not.toBeNull();
    expect(el.querySelector('details.more #t-interval')).not.toBeNull();
    expect(el.textContent).not.toContain('Preset: ');
  });

  for (const admin of [true, false]) {
    it(`shows the raw error of a crashed test under Details to ${admin ? 'an admin' : 'nobody but admins'}`, async () => {
      Object.assign(TestBed.inject(SessionService), { isAdmin: signal(admin) });
      track.mockImplementation((id: string) => ({
        ...finishedHandle(id, 'failed'),
        error: signal('The job stopped because of a problem on our side.'),
        errorDetail: signal('RuntimeError: kaboom'),
      }));
      buttonNamed('Run backtest').click();
      const req = await nextRequest(
        controller,
        '/api/studio/drafts/draft_abc123/backtests',
        'POST',
      );
      req.flush({ ...job('job_bt', null), status: 'queued', progress: 0 });
      await settle();
      const failure = el.querySelector('app-job-failure')!;
      expect(failure.textContent).toContain('problem on our side');
      if (admin) {
        expect(failure.querySelector('details code')!.textContent).toContain('kaboom');
      } else {
        expect(failure.querySelector('details')).toBeNull();
        expect(el.textContent).not.toContain('kaboom');
      }
    });
  }

  it('says so when the finished result cannot be read', async () => {
    buttonNamed('Run backtest').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/backtests', 'POST');
    req.flush({ ...job('job_bt', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_bt')).flush(
      { title: 'Server error', status: 500, detail: 'lake is busy' },
      { status: 500, statusText: 'Server Error' },
    );
    await settle();
    expect(el.querySelector('app-backtest-result')).toBeNull();
    expect(el.textContent).toContain('Backtest finished, but its result could not load');
    expect(el.textContent).toContain('Lake is busy. Try again.');
  });

  it('default request carries non-zero costs (UX-06)', async () => {
    const select = el.querySelector('#t-cost') as HTMLSelectElement;
    expect(select.selectedOptions[0].textContent?.trim()).toBe('Default costs');
    expect(el.textContent).toContain('The fees and slippage your admin set up for backtests.');

    buttonNamed('Run backtest').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/backtests', 'POST');
    const body = req.request.body as Record<string, unknown>;
    // "Default costs" sends no cost fields: the server charges the configured costs.
    expect(body['cost_model']).toBeUndefined();
    expect(body['slippage_bps']).toBeUndefined();
    expect(body['fee_per_trade']).toBeUndefined();
    // Up to today for a backtest; it starts two years before the lockbox.
    expect(body['start']).toBe(defaultLabWindow().start);
    expect(body['end']).toBe(defaultWindow().end);
    req.flush({ ...job('job_bt', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_bt')).flush(job('job_bt', RESULT));
    await settle();
  });

  it('sends flat slippage and fee only when picked', async () => {
    set('#t-cost', 'flat');
    set('#t-slippage', '7', 'input');
    set('#t-fee', '1', 'input');
    buttonNamed('Run backtest').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/backtests', 'POST');
    expect(req.request.body).toMatchObject({ slippage_bps: 7, fee_per_trade: 1 });
    expect((req.request.body as Record<string, unknown>)['cost_model']).toBeUndefined();
    req.flush({ ...job('job_bt', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_bt')).flush(job('job_bt', RESULT));
    await settle();
  });

  it('charges the IBKR fees a person picked, in the backtest and the lab run', async () => {
    set('#t-cost', 'ibkr_fixed');
    buttonNamed('Run backtest').click();
    const test = await nextRequest(controller, '/api/studio/drafts/draft_abc123/backtests', 'POST');
    expect(test.request.body).toMatchObject({ cost_model: 'ibkr_fixed' });
    test.flush({ ...job('job_bt', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_bt')).flush(job('job_bt', RESULT));
    await settle();

    buttonNamed('Run lab').click();
    const lab = await nextRequest(controller, '/api/studio/drafts/draft_abc123/lab-runs', 'POST');
    expect(lab.request.body).toMatchObject({ cost_model: 'ibkr_fixed' });
    lab.flush({ ...job('job_lab', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_lab')).flush(job('job_lab', LAB));
    await settle();
  });

  it('draft-test lists the presets and sends preset: promotion (UX-21)', async () => {
    const suites = [...el.querySelectorAll<HTMLInputElement>('input[name="t-suite"]')];
    expect(suites.map((r) => r.value)).toEqual(['quick', 'standard', 'promotion', 'custom']);
    const labels = [...el.querySelectorAll('.suite-name')].map((n) => n.textContent?.trim());
    expect(labels).toContain('Full');
    // The legacy alias of the permutation test is never offered.
    expect(el.textContent).not.toContain('permutation (legacy)');

    suites[2].click();
    fixture.detectChanges();
    expect(el.textContent).toContain('Shuffled prices');
    buttonNamed('Run lab').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/lab-runs', 'POST');
    const body = req.request.body as Record<string, unknown>;
    expect(body['preset']).toBe('promotion');
    expect(body['survival_tests']).toBeUndefined();
    req.flush({ ...job('job_lab', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_lab')).flush(job('job_lab', LAB));
    await settle();
  });

  it('sends picked tests for a custom suite, without the legacy alias', async () => {
    const custom = el.querySelector<HTMLInputElement>('input[name="t-suite"][value="custom"]')!;
    custom.click();
    fixture.detectChanges();
    const boxes = [...el.querySelectorAll<HTMLInputElement>('.test-options input[type=checkbox]')];
    expect(boxes.length).toBeGreaterThan(10);
    // Starts from the suite in view (quick): out of sample, look-ahead and period stability.
    expect(boxes.filter((b) => b.checked)).toHaveLength(3);
    buttonNamed('Run lab').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/lab-runs', 'POST');
    expect(req.request.body).toMatchObject({
      survival_tests: ['oos', 'period_stability', 'lookahead'],
    });
    expect((req.request.body as Record<string, unknown>)['preset']).toBeUndefined();
    req.flush({ ...job('job_lab', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_lab')).flush(job('job_lab', LAB));
    await settle();
  });

  it('refuses to run without tickers or with an inverted window', async () => {
    setTickers(fixture, 't-tickers', []);
    set('#t-start', '2026-05-01');
    set('#t-end', '2026-01-01');
    buttonNamed('Run backtest').click();
    await settle();
    expect(el.textContent).toContain('Enter at least one ticker');
    expect(el.textContent).toContain('start date must be before the end date');
  });

  it('starts a lab run with the default window on dates before the lockbox (REQ-LAB-DATA-12)', async () => {
    // The window ends today: the setup says the lab run stops the day before the lockbox.
    expect(el.textContent).toContain(`Lab runs end on ${dayBefore(LOCKBOX_START)}`);
    expect(el.querySelector('#t-lockbox-reason')).toBeNull();
    buttonNamed('Run lab').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/lab-runs', 'POST');
    const body = req.request.body as Record<string, string>;
    expect(body['end']).toBe(dayBefore(LOCKBOX_START));
    expect(body['start'] < body['end']).toBe(true);
    expect(body['open_lockbox_reason']).toBeUndefined();
    req.flush({ ...job('job_lab', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_lab')).flush(job('job_lab', LAB));
    await settle();
  });

  it('lets an admin open the lockbox of a code draft with a reason', async () => {
    admin.set(true);
    fixture.detectChanges();
    // A rule draft has one way in, for everybody: the final check.
    expect(el.querySelector('#t-lockbox-reason')).toBeNull();
    fixture.componentRef.setInput(
      'draft',
      makeDraft({ kind: 'code', source_code: 'class S: pass' }),
    );
    fixture.detectChanges();
    const reason = el.querySelector<HTMLInputElement>('#t-lockbox-reason')!;
    expect(reason).not.toBeNull();
    reason.value = 'Final check before going live';
    reason.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(el.textContent).toContain('This run reads the lockbox');
    buttonNamed('Run lab').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/lab-runs', 'POST');
    expect(req.request.body).toMatchObject({
      end: defaultWindow().end,
      open_lockbox_reason: 'Final check before going live',
    });
    req.flush({ ...job('job_lab', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_lab')).flush(job('job_lab', LAB));
    await settle();
  });

  it('shows a lockbox refusal by the window with a one-click fix, not as a toast', async () => {
    const error = vi.spyOn(TestBed.inject(ToastService), 'error');
    buttonNamed('Run lab').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/lab-runs', 'POST');
    const sent = (req.request.body as Record<string, string>)['end'];
    req.flush(
      { title: 'Unprocessable', status: 422, detail: REFUSAL },
      { status: 422, statusText: 'Unprocessable Entity' },
    );
    // The lockbox is read again: here it starts a month earlier than the console knew.
    const later = new Date(`${LOCKBOX_START}T00:00:00Z`);
    later.setUTCMonth(later.getUTCMonth() - 1);
    const moved = later.toISOString().slice(0, 10);
    (await nextRequest(controller, '/api/lab/lockbox')).flush({
      months: 13,
      start: moved,
      openings: [],
    });
    await settle();
    expect(error).not.toHaveBeenCalled();
    expect(sent).toBe(dayBefore(LOCKBOX_START));
    expect(el.textContent).toContain('Lab runs end on ' + dayBefore(moved));
    buttonNamed('Run lab').click();
    const again = await nextRequest(controller, '/api/studio/drafts/draft_abc123/lab-runs', 'POST');
    expect((again.request.body as Record<string, string>)['end']).toBe(dayBefore(moved));
    again.flush({ ...job('job_lab', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_lab')).flush(job('job_lab', LAB));
    await settle();
  });

  it('toasts any other refusal as before', async () => {
    const error = vi.spyOn(TestBed.inject(ToastService), 'error');
    buttonNamed('Run lab').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/lab-runs', 'POST');
    req.flush(
      { title: 'Unprocessable', status: 422, detail: 'the window is longer than 20 years' },
      { status: 422, statusText: 'Unprocessable Entity' },
    );
    await settle();
    expect(error).toHaveBeenCalledWith(
      expect.stringContaining('longer than 20 years'),
      expect.anything(),
    );
  });

  it('holds a lab run whose whole window sits in the lockbox and offers a fix', async () => {
    const inside = new Date(`${LOCKBOX_START}T00:00:00Z`);
    inside.setUTCDate(inside.getUTCDate() + 10);
    set('#t-start', inside.toISOString().slice(0, 10));
    expect(el.textContent).toContain('Start the window before it');
    buttonNamed('Run lab').click();
    await settle();
    controller.expectNone('/api/studio/drafts/draft_abc123/lab-runs');
    buttonNamed('Use two years before the lockbox').click();
    fixture.detectChanges();
    expect((el.querySelector('#t-start') as HTMLInputElement).value).toBe(defaultLabWindow().start);
    expect((el.querySelector('#t-end') as HTMLInputElement).value).toBe(dayBefore(LOCKBOX_START));
  });

  it('runs a lab run and shows survival verdicts as pass / fail pills', async () => {
    buttonNamed('Run lab').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/lab-runs', 'POST');
    expect(req.request.body).toMatchObject({
      universe: ['AAPL.US'],
      objective: 'sharpe',
      preset: 'quick',
    });
    req.flush({ ...job('job_lab', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_lab')).flush(job('job_lab', LAB));
    await settle();

    const text = el.textContent ?? '';
    expect(el.querySelector('app-lab-run-result')).not.toBeNull();
    expect(text).toContain('Failed');
    const pills = [...el.querySelectorAll('app-lab-run-result .test app-status-pill')].map((p) =>
      p.textContent?.trim(),
    );
    // The failed test leads (ux-ease flow 4).
    expect(pills).toEqual(['Failed', 'Passed']);
    expect(text).toContain('Out of sample');
    expect(text).toContain('Its results swung too much');
  });

  describe('the hypothesis (REQ-STRAT-STUDIO-23)', () => {
    const box = () => el.querySelector<HTMLTextAreaElement>('#t-hypothesis');

    it('asks for it before the first lab run and sends nothing without it', async () => {
      document.body.append(el);
      fixture.componentRef.setInput('hypothesis', 'too short');
      fixture.detectChanges();
      expect(box()!.getAttribute('aria-invalid')).toBe('false');
      buttonNamed('Run lab').click();
      await settle();
      expect(el.textContent).toContain('Write at least 20 characters');
      expect(box()!.getAttribute('aria-invalid')).toBe('true');
      expect(document.activeElement).toBe(box());
      controller.expectNone('/api/studio/drafts/draft_abc123/lab-runs');
      el.remove();
    });

    it('hands what is typed to the page, which keeps it with the rules', () => {
      const typed: string[] = [];
      fixture.componentInstance.hypothesisChange.subscribe((v) => typed.push(v));
      set('#t-hypothesis', 'Index funds must buy on the close.', 'input');
      expect(typed).toEqual(['Index funds must buy on the close.']);
    });

    it('points a code draft at its class instead', () => {
      fixture.componentRef.setInput('draft', makeDraft({ kind: 'code', source_code: 'x = 1' }));
      fixture.detectChanges();
      expect(box()).toBeNull();
      expect(el.textContent).toContain('needs the class to say why it should work');
    });
  });

  describe('runs after a reload (REQ-STRAT-STATE-8)', () => {
    const request = {
      universe: ['MSFT.US'],
      start: '2025-01-01',
      end: '2025-06-30',
      interval: '1d',
    };

    async function reopen(next: DraftJobs): Promise<void> {
      fixture.componentRef.setInput('draft', makeDraft({ id: 'draft_2' }));
      fixture.detectChanges();
      (await nextRequest(controller, '/api/studio/drafts/draft_2/jobs')).flush(next);
      await settle();
    }

    it('shows the last finished backtest again, without a toast', async () => {
      const success = vi.spyOn(TestBed.inject(ToastService), 'success');
      await reopen({ backtest: { job: job('job_old', null), request }, lab_run: null });
      (await nextRequest(controller, '/api/jobs/job_old')).flush(job('job_old', RESULT));
      await settle();
      expect(el.querySelector('app-backtest-result')).not.toBeNull();
      expect(el.textContent).toContain('Started');
      expect(success).not.toHaveBeenCalled();
    });

    it('offers a failed run again with the same request', async () => {
      track.mockImplementation((id: string) => finishedHandle(id, 'failed'));
      await reopen({
        backtest: { job: { ...job('job_bad', null), status: 'failed' }, request },
        lab_run: null,
      });
      track.mockImplementation((id: string) => finishedHandle(id));
      buttonNamed('Try again').click();
      const req = await nextRequest(controller, '/api/studio/drafts/draft_2/backtests', 'POST');
      expect(req.request.body).toEqual(request);
      req.flush({ ...job('job_new', null), status: 'queued', progress: 0 });
      (await nextRequest(controller, '/api/jobs/job_new')).flush(job('job_new', RESULT));
      await settle();
      expect(el.querySelector('app-backtest-result')).not.toBeNull();
    });
  });

  describe('a result and the rules on the page (REQ-FLOW-HONEST-1)', () => {
    const request = { universe: ['AAPL.US'], start: '2025-01-01', end: '2025-06-30' };
    const old = () => !!el.querySelector('.old');
    const spec = (period: number) => {
      const raw = structuredClone(RSI_TEMPLATE_SPEC);
      raw.indicators[0].period = period;
      return toDoc(raw);
    };

    async function reopen(rules_changed: boolean): Promise<void> {
      fixture.componentRef.setInput('spec', spec(14));
      fixture.componentRef.setInput('draft', makeDraft({ id: 'draft_2' }));
      fixture.detectChanges();
      (await nextRequest(controller, '/api/studio/drafts/draft_2/jobs')).flush({
        backtest: { job: job('job_old', null), request, rules_changed },
        lab_run: null,
      });
      await settle();
      (await nextRequest(controller, '/api/jobs/job_old')).flush(job('job_old', RESULT));
      await settle();
    }

    it('an edit starts no test and marks the result as from older rules', async () => {
      await reopen(false);
      expect(old()).toBe(false);
      fixture.componentRef.setInput('spec', { ...spec(14), hypothesis: 'Why it works' });
      fixture.detectChanges();
      expect(old()).toBe(false); // the reason decides no trade
      fixture.componentRef.setInput('spec', spec(10));
      await settle();
      expect(old()).toBe(true);
      controller.expectNone((r) => r.method === 'POST');
      fixture.componentRef.setInput('spec', spec(14));
      fixture.detectChanges();
      expect(old()).toBe(false); // the edit was taken back
    });

    it('a result the server knows as older stays marked', async () => {
      await reopen(true);
      expect(old()).toBe(true);
    });
  });

  it('brings the trader to the next step a result asks for (REQ-FLOW-TEST-9)', async () => {
    const went: string[] = [];
    fixture.componentInstance.goTo.subscribe((tab) => went.push(tab));
    buttonNamed('Run backtest').click();
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/backtests', 'POST');
    req.flush({ ...job('job_bt', null), status: 'queued', progress: 0 });
    (await nextRequest(controller, '/api/jobs/job_bt')).flush(
      job('job_bt', { ...RESULT, trade_count: 0, summary: flowSummary() }),
    );
    await settle();
    expect(el.querySelector('app-flow-result')).not.toBeNull();
    buttonNamed('Change the rules').click();
    expect(went).toEqual(['build']);

    const act = (code: string) =>
      (fixture.componentInstance as unknown as { act(c: string): void }).act(code);
    document.body.append(el);
    for (const [code, id] of [
      ['longer', 't-start'],
      ['prices', 't-tickers-input'],
      ['costs_on', 't-run-backtest'],
      ['write_why', 't-hypothesis'],
      ['lab', 't-run-lab'],
    ]) {
      act(code);
      expect(document.activeElement?.id, code).toBe(id);
    }
    act('trial');
    expect(went).toEqual(['build', 'ship']);
  });

  describe('the practice end (REQ-FLOW-HONEST-7, -16)', () => {
    const END = '2025-06-30';

    /** The server's answer to every read of the checks so far. */
    async function checks(view: Partial<FlowChecksView> = {}): Promise<void> {
      for (const req of controller.match((r) => r.url.endsWith('/checks')))
        req.flush({
          n_checks: 3,
          n_checks_person: 8,
          practice_end: END,
          practice_end_latest: dayBefore(LOCKBOX_START),
          moves: [],
          seen_until: null,
          clean_from: null,
          ...view,
        });
      await settle();
    }

    it('says where the tests stop and how often the strategy was checked', async () => {
      await checks();
      const note = el.querySelector('app-practice-note')!.textContent!;
      expect(note).toContain(`Practice window ends on ${END}`);
      expect(note).toContain('Checks of this strategy so far: 3.');
      expect(note).toContain('Checks of all your strategies in the last 12 months: 8.');
      expect(note).toContain('one number changed');
      expect(note).not.toContain('Already looked');
      expect(note).not.toContain('Checks its maker did');
      expect(el.textContent).toContain(`Tests of this strategy end on ${END}`);
      expect(el.textContent).not.toContain('Lab runs end on');
    });

    it("keeps the maker's checks of a copied strategy in view (REQ-LEAD-LIB-6)", async () => {
      await checks({ n_checks: 0, n_checks_before: 14 });
      const note = el.querySelector('app-practice-note')!.textContent!;
      expect(note).toContain('Checks of this strategy so far: 0.');
      expect(note).toContain('Checks its maker did before you copied it: 14.');
    });

    it('says which months an older test already saw (REQ-FLOW-MIG-5)', async () => {
      await checks({ seen_until: '2026-05-01', clean_from: '2027-05-02' });
      const note = el.querySelector('app-practice-note .seen')!.textContent!;
      expect(note).toContain('Already looked at these months');
      expect(note).toContain('read up to 2026-05-01');
      expect(note).toContain('from 2027-05-02 on');
    });

    it('says when the names were chosen with hindsight and why a final check is not clean (REQ-FLOW-BLOCK-16)', async () => {
      await checks({
        names_chosen: true,
        names_chosen_on: '2026-12-01',
        lockbox_doubts: ['list_made_later', 'months_seen'],
      });
      const note = el.querySelector('app-practice-note .names')!.textContent!;
      expect(note).toContain('Chosen knowing what happened later');
      expect(note).toContain('List made on 2026-12-01.');
      expect(note).toContain('would not be clean today');
      expect(note).toContain('made after the practice window ended');
      // The months seen have their own line, with their date.
      expect(note).not.toContain('already looked at those months');
    });

    it('ends a lab run there and shows the check with its result', async () => {
      await checks();
      set('#t-start', '2024-01-01');
      buttonNamed('Run lab').click();
      const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/lab-runs', 'POST');
      expect(req.request.body).toMatchObject({ start: '2024-01-01', end: END });
      req.flush({ ...job('job_lab', null), status: 'queued', progress: 0 });
      const result: LabRunView = {
        ...LAB,
        survival_reports: [
          { test_id: 'oos', passed: true, notes: '', metrics: {} },
          { test_id: 'pbo', passed: true, not_needed: true, notes: '', metrics: {} },
        ],
        verdict: 'pass',
        checks: { practice_end: END, asked_end: '2026-04-01', n_checks: 4, data_changed: true },
      };
      (await nextRequest(controller, '/api/jobs/job_lab')).flush(job('job_lab', result));
      await settle();
      const text = el.querySelector('app-lab-run-result')!.textContent!;
      expect(text).toContain(`It stopped on ${END}, not 2026-04-01.`);
      expect(text).toContain('Data changed.');
      expect(text).toContain('checked 4 times so far');
      // the test that was not needed is no pass
      expect(text).toContain('It passed the robustness test');
      expect(text).toContain('Not needed: the strategy has one setting');
      await checks({ n_checks: 4 });
      expect(el.textContent).toContain('Checks of this strategy so far: 4.');
    });

    it('holds a window that starts after it, with a one-click fix', async () => {
      await checks();
      set('#t-start', '2025-08-01');
      buttonNamed('Run backtest').click();
      await settle();
      controller.expectNone((r) => r.method === 'POST');
      expect(el.textContent).toContain(`Tests of this strategy end on ${END}. Start the window`);
      buttonNamed('Use the two years before it').click();
      fixture.detectChanges();
      expect(el.querySelector<HTMLInputElement>('#t-start')!.value).toBe('2023-06-30');
      expect(el.querySelector<HTMLInputElement>('#t-end')!.value).toBe(END);
    });

    it('moves it forward after a confirm, never back', async () => {
      const ask = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
      await checks();
      const input = el.querySelector<HTMLInputElement>('#t-practice-end')!;
      expect([input.min, input.max]).toEqual(['2025-07-01', dayBefore(LOCKBOX_START)]);
      set('#t-practice-end', '2025-06-01');
      expect(buttonNamed('Move forward').disabled).toBe(true);
      set('#t-practice-end', '2025-09-30');
      buttonNamed('Move forward').click();
      const url = '/api/studio/drafts/draft_abc123/practice-end';
      const req = await nextRequest(controller, url, 'POST');
      expect(req.request.body).toEqual({ practice_end: '2025-09-30' });
      expect(ask).toHaveBeenCalledOnce();
      req.flush({
        n_checks: 3,
        n_checks_person: 8,
        practice_end: '2025-09-30',
        practice_end_latest: '2025-09-30',
        moves: [{ moved_at: '2026-12-14T10:00:00Z', from_day: END, to_day: '2025-09-30' }],
        seen_until: null,
        clean_from: null,
      });
      await settle();
      const note = el.querySelector('app-practice-note')!;
      expect(note.textContent).toContain(`2026-12-14: from ${END} to 2025-09-30`);
      expect(note.querySelector('#t-practice-end')).toBeNull(); // nowhere left to go
    });
  });

  it('disables backtests and lab runs with a reason without lab.run (UI-06)', () => {
    labAllowed.set(false);
    fixture.detectChanges();
    expect(buttonNamed('Run backtest').disabled).toBe(true);
    expect(buttonNamed('Run lab').disabled).toBe(true);
    expect(el.querySelectorAll('.permission-note')).toHaveLength(2);
    expect(el.textContent).toContain('Traders and admins only.');
  });
});
