import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { TRADER } from '../../../testing/auth-fixtures';
import { setTickers, submitButton } from '../../../testing/ticker-field';
import { nextRequest, page, tick } from '../../../testing/http';
import { CATALOG, MOMENTUM, lockboxView } from '../../../testing/lab-fixtures';
import type { Job, MeView, SweepResultView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { JOB_FETCH, JOB_POLL_MS } from '../../core/jobs/jobs.service';
import { rankSweepRows } from '../../shared/lab-results/sweep-result';
import { SWEEP_RESULT } from './lab-test-fixtures';
import { SweepsPage } from './sweeps.page';

function job(patch: Partial<Job>): Job {
  return {
    id: 'sw-1',
    kind: 'lab_sweep',
    status: 'succeeded',
    progress: 1,
    created_at: '2026-09-26T10:00:00Z',
    params: {},
    ...patch,
  };
}

describe('SweepsPage', () => {
  let fixture: ComponentFixture<SweepsPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let posted: unknown[];
  let resultStatus: number;
  let status: Job['status'];
  let sweep: SweepResultView;
  /** Result loads held back, so the loading state can be seen (REQ-LAB-STATE-1). */
  let held: TestRequest[] | null;

  beforeEach(() => {
    posted = [];
    held = null;
    resultStatus = 200;
    status = 'succeeded';
    sweep = SWEEP_RESULT;
    TestBed.configureTestingModule({
      imports: [SweepsPage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: JOB_FETCH, useValue: () => Promise.reject(new Error('no stream')) },
        { provide: JOB_POLL_MS, useValue: 1 },
      ],
    });
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function create(me: MeView = TRADER): Promise<void> {
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(me);
    await loading;
    fixture = TestBed.createComponent(SweepsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    await settle();
  }

  function respond(req: TestRequest): void {
    const path = new URL(req.request.urlWithParams, 'http://localhost').pathname;
    if (req.request.method === 'POST' && path === '/api/lab/sweeps') {
      posted.push(req.request.body);
      return req.flush(job({ status: 'queued', progress: 0 }));
    }
    if (req.request.method === 'POST' && path === '/api/jobs/sw-1/cancel') {
      status = 'cancelled';
      return req.flush(job({ status }));
    }
    switch (path) {
      case '/api/catalog/strategies':
        return req.flush(CATALOG);
      case '/api/catalog/intervals':
        return req.flush([{ code: '1d', is_intraday: false, seconds: 86400 }]);
      case '/api/lab/lockbox':
        return req.flush(lockboxView());
      case '/api/universes':
        return req.flush(page([{ id: 'sp500', kind: 'index', name: 'S&P 500' }]));
      case '/api/jobs/sw-1':
        return req.flush(job({ status }));
      case '/api/lab/sweeps/sw-1/result':
        if (held) return void held.push(req);
        return resultStatus === 200
          ? req.flush(sweep)
          : req.flush(
              { title: 'x', status: resultStatus, detail: 'Result store is down.' },
              { status: resultStatus, statusText: 'x' },
            );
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

  /** REQ-LAB-RUN-12: every sweep says what it looks for and how it could fail. */
  function why(): void {
    for (const [id, value] of [
      ['#sw-hypothesis', 'Trends persist for weeks here'],
      ['#sw-premortem', 'Chop'],
    ]) {
      const node = el.querySelector<HTMLTextAreaElement>(id)!;
      node.value = value;
      node.dispatchEvent(new Event('input'));
    }
    fixture.detectChanges();
  }

  it('posts the sweep, follows it and ranks the rows best first', async () => {
    await create();
    setTickers(fixture, 'sw-tickers', ['SPY.US', 'QQQ.US']);
    const pick = [...el.querySelectorAll<HTMLLabelElement>('.tests label.check')].find((l) =>
      l.textContent!.includes('Momentum'),
    )!;
    pick.querySelector('input')!.click();
    why();
    submitButton(el).click();
    await settle();

    expect(posted[0]).toMatchObject({
      universe: ['SPY.US', 'QQQ.US'],
      strategies: [MOMENTUM.class_path],
      preset: 'quick',
      budget: 20,
    });
    const names = [...el.querySelectorAll('app-sweep-result tbody tr .name')].map((n) =>
      n.textContent!.trim(),
    );
    expect(names).toEqual(['Momentum', 'Buy and hold', 'Economy filter']);
    const text = el.querySelector('app-sweep-result')!.textContent!;
    expect(text).toContain('2 of 2');
    expect(text).toContain('Not available');
    expect(text).toContain('needs an inner strategy');
  });

  it('sends a universe id when a saved universe is picked', async () => {
    await create();
    const universe = [...el.querySelectorAll<HTMLLabelElement>('.basket label')].find((l) =>
      l.textContent!.includes('saved universe'),
    )!;
    universe.querySelector('input')!.click();
    fixture.detectChanges();
    const select = el.querySelector<HTMLSelectElement>('#sw-universe')!;
    select.value = 'sp500';
    select.dispatchEvent(new Event('change'));
    why();
    submitButton(el).click();
    await settle();
    expect(posted[0]).toMatchObject({ universe_id: 'sp500' });
    expect((posted[0] as Record<string, unknown>)['universe']).toBeUndefined();
  });

  it('shows a failed result load inline with Retry', async () => {
    resultStatus = 500;
    await create();
    setTickers(fixture, 'sw-tickers', ['SPY.US']);
    why();
    submitButton(el).click();
    await settle();
    expect(el.textContent).toContain('Could not load the sweep result');

    resultStatus = 200;
    const retry = [...el.querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent!.includes('Try again'),
    )!;
    retry.click();
    await settle();
    expect(el.querySelector('app-sweep-result')).not.toBeNull();
  });

  it('has a designed loading, empty and success state (REQ-LAB-STATE-1)', async () => {
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    await loading;
    fixture = TestBed.createComponent(SweepsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    // Before the strategies arrive: a loading state, never an empty form.
    expect(el.querySelector('app-loading-state')?.textContent).toContain('Loading strategies');
    expect(el.querySelector('app-sweep-form')).toBeNull();
    await settle();
    expect(el.querySelector('app-sweep-form')).not.toBeNull();
    // Nothing started yet: the result panel says what will show there.
    const empty = el.querySelector('.result-panel app-empty-state')!;
    expect(empty.textContent).toContain('No sweep running');

    held = [];
    setTickers(fixture, 'sw-tickers', ['SPY.US']);
    why();
    submitButton(el).click();
    await settle();
    expect(el.querySelector('.result-panel app-loading-state')?.textContent).toContain(
      'Loading the sweep result',
    );
    expect(el.querySelector('.result-panel app-empty-state')).toBeNull();

    const waiting = held;
    held = null;
    waiting.forEach(respond);
    await settle();
    expect(el.querySelector('.result-panel app-loading-state')).toBeNull();
    expect(el.querySelector('app-sweep-result')).not.toBeNull();
  });

  it('shows a note instead of Start to someone without lab access', async () => {
    await create({ ...TRADER, role: 'viewer', scopes: ['read'] });
    expect(() => submitButton(el)).toThrow('No submit button');
    expect(el.querySelector('.permission-note')?.textContent).toContain(
      'This needs the Trader role. Ask an admin to give it to you.',
    );
  });

  it('a running sweep can be cancelled and keeps its finished rows (REQ-LAB-SWEEP-7)', async () => {
    status = 'running';
    await create();
    setTickers(fixture, 'sw-tickers', ['SPY.US']);
    why();
    submitButton(el).click();
    await settle(4);
    sweep = {
      ...SWEEP_RESULT,
      stopped: true,
      cancelled: 1,
      rows: [
        SWEEP_RESULT.rows[0],
        { strategy: 'momentum', ticker: null, verdict: 'cancelled', best_score: null },
      ],
    };
    [...el.querySelectorAll<HTMLButtonElement>('button')]
      .find((b) => b.textContent!.includes('Cancel sweep'))!
      .click();
    await settle();
    const text = el.querySelector('app-sweep-result')!.textContent!;
    expect(text).toContain('Stopped before the end');
    expect(text).toContain('Cancelled');
    expect(text).toContain('Not run, the sweep was stopped');
    expect(el.querySelectorAll('app-sweep-result tbody tr')).toHaveLength(2);
  });

  it('shows how many settings were tried in all runs of each strategy (REQ-LAB-LEDG-8)', async () => {
    sweep = {
      ...SWEEP_RESULT,
      rows: [{ ...SWEEP_RESULT.rows[2], n_trials: 20, n_trials_class: 3140 }],
    };
    await create();
    setTickers(fixture, 'sw-tickers', ['SPY.US']);
    why();
    submitButton(el).click();
    await settle();
    const table = el.querySelector('app-sweep-result')!.textContent!;
    expect(table).toContain('Settings tried in all runs');
    expect(table).toContain('3,140');
  });

  it('ranks by the score that allows for the strategies tried, the plain rank beside it (REQ-LAB-SWEEP-4)', async () => {
    const [hold, macro, momentum] = SWEEP_RESULT.rows;
    const rows = [
      { ...hold, rank: 1, raw_rank: 1, adjusted_score: 0.91 },
      macro,
      { ...momentum, rank: 2, raw_rank: 2, adjusted_score: 0.4 },
    ];
    const ranked = rankSweepRows(rows);
    expect(ranked.map((r) => [r.rank, r.strategy, r.raw_rank ?? null])).toEqual([
      [1, 'buy_and_hold', 1],
      [2, 'momentum', 2],
      [3, 'macro_regime', null],
    ]);
    sweep = { ...SWEEP_RESULT, rows };
    await create();
    setTickers(fixture, 'sw-tickers', ['SPY.US']);
    why();
    submitButton(el).click();
    await settle();
    const table = el.querySelector('app-sweep-result')!.textContent!;
    expect(table).toContain('Chance it is not luck');
    expect(table).toContain('Plain rank');
    expect(table).toContain('91%');
  });

  it('ranks passes first, then higher scores, errors last', () => {
    const ranked = rankSweepRows(SWEEP_RESULT.rows);
    expect(ranked.map((r) => [r.rank, r.strategy, r.testsPassed, r.testsRun])).toEqual([
      [1, 'momentum', 2, 2],
      [2, 'buy_and_hold', 1, 2],
      [3, 'macro_regime', 0, 0],
    ]);
  });
});
