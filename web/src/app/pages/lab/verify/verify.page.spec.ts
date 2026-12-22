import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { TRADER } from '../../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../../testing/http';
import type { Job, VerifyReportView, VerifyResultView } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { SessionService } from '../../../core/auth/session.service';
import { JOB_FETCH, JOB_POLL_MS } from '../../../core/jobs/jobs.service';
import {
  LabVerifyPage,
  verifyChanges,
  verifyDelta,
  verifyScore,
  verifyVerdict,
} from './verify.page';

function report(over: Partial<VerifyReportView> = {}): VerifyReportView {
  return {
    target: 'lab_1',
    kind: 'run',
    class_path: 'm:Momentum',
    run_id: 'lab_1',
    objective: 'sharpe',
    tolerance: 0.05,
    stored_score: 1.2,
    current_score: 0.9,
    score_delta: -0.3,
    moved: true,
    data_changed: true,
    changed_tickers: ['UP.US'],
    restated_tickers: [],
    config_changed: false,
    code_changed: true,
    code_from: 'aaaaaaaaaaaa',
    code_to: 'bbbbbbbbbbbb',
    code_note: 'Code changed since this run: aaaaaaaaaaaa to bbbbbbbbbbbb',
    universe_changed: null,
    universe_changed_tickers: [],
    stale: true,
    error: null,
    ...over,
  };
}

const RESULT: VerifyResultView = {
  checked: 1,
  moved: ['lab_1'],
  reports: [report()],
  alerted: false,
  checked_at: '2026-12-15T09:00:00+00:00',
};

function job(patch: Partial<Job>): Job {
  return {
    id: 'v-1',
    kind: 'lab_verify',
    status: 'succeeded',
    progress: 1,
    created_at: '2026-12-15T09:00:00Z',
    params: {},
    ...patch,
  };
}

describe('verify helpers', () => {
  it('reads a check in plain words', () => {
    expect(verifyVerdict(report()).label).toBe('Moved');
    expect(verifyVerdict(report({ moved: false })).label).toBe('Data changed');
    expect(verifyVerdict(report({ moved: false, stale: false })).label).toBe('Same score');
    expect(verifyVerdict(report({ moved: false, stale: false, error: 'x' })).label).toBe(
      'Could not check',
    );
    expect(verifyScore(1.2)).toBe('1.200');
    expect(verifyDelta(-0.3)).toContain('0.300');
    expect(
      verifyChanges(report({ universe_changed: true, universe_changed_tickers: ['B.US'] })),
    ).toEqual(['Prices changed for UP.US.', 'The list of stocks changed for B.US.']);
  });
});

describe('LabVerifyPage', () => {
  let fixture: ComponentFixture<LabVerifyPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let posted: unknown[];
  /** What the recent checks and the result answer in this test. */
  let checksAnswer: 'one' | 'none' | 'error' | 'held';
  let resultAnswer: VerifyResultView | 'error' | 'held';
  let held: TestRequest[];

  function respond(req: TestRequest): void {
    const path = new URL(req.request.urlWithParams, 'http://localhost').pathname;
    if (req.request.method === 'POST' && path === '/api/lab/verify') {
      posted.push(req.request.body);
      return req.flush(job({ status: 'queued', progress: 0 }));
    }
    switch (path) {
      case '/api/lab/verify/checks':
        if (checksAnswer === 'held') return void held.push(req);
        if (checksAnswer === 'error') return req.flush('down', { status: 503, statusText: 'x' });
        if (checksAnswer === 'none') return req.flush({ checks: [] });
        return req.flush({
          checks: [{ id: 1, checked_at: '2026-12-01T06:00:00+00:00', report: report() }],
        });
      case '/api/jobs/v-1':
        return req.flush(job({}));
      case '/api/lab/verify/jobs/v-1/result':
        if (resultAnswer === 'held') return void held.push(req);
        if (resultAnswer === 'error') return req.flush('down', { status: 503, statusText: 'x' });
        return req.flush(resultAnswer);
    }
    throw new Error(`unexpected ${req.request.method} ${path}`);
  }

  async function settle(rounds = 10): Promise<void> {
    for (let i = 0; i < rounds; i++) {
      controller.match(() => true).forEach(respond);
      await tick(5);
      fixture.detectChanges();
    }
  }

  async function open(): Promise<void> {
    fixture = TestBed.createComponent(LabVerifyPage);
    fixture.componentRef.setInput('target', 'lab_1');
    el = fixture.nativeElement;
    fixture.detectChanges();
    await settle();
  }

  beforeEach(async () => {
    posted = [];
    held = [];
    checksAnswer = 'one';
    resultAnswer = RESULT;
    TestBed.configureTestingModule({
      imports: [LabVerifyPage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: JOB_FETCH, useValue: () => Promise.reject(new Error('no stream')) },
        { provide: JOB_POLL_MS, useValue: 1 },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    await loading;
    await open();
  });

  afterEach(() => controller.verify());

  it('lists the recent checks of the target it was opened for', () => {
    expect(el.querySelector<HTMLInputElement>('#verify-target')!.value).toBe('lab_1');
    const history = el.querySelector('.history')!;
    expect(history.textContent).toContain('lab_1');
    expect(history.textContent).toContain('1.200 to 0.900');
    expect(history.textContent).toContain('Moved');
  });

  it('checks the target again and says the code change first', async () => {
    el.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await settle();
    expect(posted).toEqual([{ targets: ['lab_1'] }]);
    const first = el.querySelector('.report')!.firstElementChild!;
    expect(first.textContent).toContain(
      'Code changed since this run: aaaaaaaaaaaa to bbbbbbbbbbbb. It was still rerun.',
    );
    const scores = el.querySelector('.scores')!.textContent!;
    expect(scores).toContain('1.200');
    expect(scores).toContain('0.900');
    expect(el.querySelector('.changes')!.textContent).toContain('Prices changed for UP.US.');
    expect(el.querySelector('.summary')!.textContent).toContain('It moved.');
  });

  it('checks every live strategy when the field is empty', async () => {
    const input = el.querySelector<HTMLInputElement>('#verify-target')!;
    input.value = '  ';
    input.dispatchEvent(new Event('input'));
    el.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await settle();
    expect(posted).toEqual([{ targets: [] }]);
  });

  it('says when nothing was checked yet (REQ-LAB-STATE-1)', async () => {
    fixture.destroy();
    checksAnswer = 'none';
    await open();
    expect(el.textContent).toContain('Nothing checked yet');
    expect(el.textContent).toContain('No checks yet');
  });

  it('shows the recent checks loading, and a retry when they fail (REQ-LAB-STATE-1)', async () => {
    fixture.destroy();
    checksAnswer = 'held';
    await open();
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    held[0].flush('down', { status: 503, statusText: 'x' });
    await settle();
    expect(el.textContent).toContain('Could not load the recent checks');
    checksAnswer = 'one';
    el.querySelector<HTMLButtonElement>('app-error-state button')!.click();
    await settle();
    expect(el.querySelector('.history')!.textContent).toContain('lab_1');
  });

  it('shows a result loading, failed, empty and in part (REQ-LAB-STATE-1)', async () => {
    const again = () => el.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    const panel = () => el.querySelector('.result-panel')!;
    resultAnswer = 'held';
    again();
    await settle();
    expect(panel().querySelector('app-loading-state')).not.toBeNull();
    held[0].flush('down', { status: 503, statusText: 'x' });
    await settle();
    expect(panel().textContent).toContain('Could not load the check');
    resultAnswer = { ...RESULT, checked: 0, moved: [], reports: [] };
    panel().querySelector<HTMLButtonElement>('app-error-state button')!.click();
    await settle();
    expect(panel().textContent).toContain('Nothing to check');
    resultAnswer = {
      ...RESULT,
      moved: [],
      reports: [report({ moved: false, stale: false, error: 'no prices for that window' })],
    };
    again();
    await settle();
    expect(panel().textContent).toContain('Could not check');
    expect(panel().textContent).toContain('no prices for that window');
  });
});
