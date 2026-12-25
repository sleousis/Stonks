import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { TRADER } from '../../../testing/auth-fixtures';
import { provideFakeChart } from '../../../testing/fake-chart';
import { nextRequest, tick } from '../../../testing/http';
import { setTickers, tickerChips } from '../../../testing/ticker-field';
import type { MeView, OptionsBacktestView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { JOB_FETCH, JOB_POLL_MS } from '../../core/jobs/jobs.service';
import { OptionsBacktest } from './options-backtest';
import { BACKTEST, BENCHMARK, STRATEGIES, UNDERLYING, job } from './options-test-fixtures';

const VIEWER: MeView = { ...TRADER, role: 'viewer', scopes: ['read'] };

describe('OptionsBacktest', () => {
  let fixture: ComponentFixture<OptionsBacktest>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let result: OptionsBacktestView;

  beforeEach(() => {
    result = {
      ...BACKTEST,
      synthetic: false,
      verdict: 'passed',
      validation: [],
      sources: ['eodhd'],
      evidence: true,
      real_quote_days: 61,
      min_real_quote_days: 60,
    };
  });

  async function render(me: MeView): Promise<void> {
    TestBed.configureTestingModule({
      imports: [OptionsBacktest],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideFakeChart(),
        { provide: JOB_FETCH, useValue: () => Promise.reject(new Error('no stream')) },
        { provide: JOB_POLL_MS, useValue: 1 },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(me);
    await loading;
    fixture = TestBed.createComponent(OptionsBacktest);
    fixture.componentRef.setInput('strategies', STRATEGIES);
    fixture.componentRef.setInput('underlyings', [UNDERLYING]);
    el = fixture.nativeElement;
    fixture.detectChanges();
    await tick(5);
    fixture.detectChanges();
  }

  afterEach(() => controller.verify());

  function respond(req: TestRequest): void {
    const path = new URL(req.request.urlWithParams, 'http://localhost').pathname;
    if (req.request.method === 'POST' && path === '/api/options/backtests') {
      return req.flush(job('ob-2', { status: 'queued', progress: 0 }));
    }
    if (path === '/api/jobs/ob-2') return req.flush(job('ob-2'));
    if (path === '/api/options/backtests/ob-2/result') {
      return req.flush(result);
    }
    throw new Error(`unexpected ${req.request.method} ${path}`);
  }

  async function settle(rounds = 20): Promise<void> {
    for (let i = 0; i < rounds; i++) {
      controller.match(() => true).forEach(respond);
      await tick(5);
      fixture.detectChanges();
    }
  }

  async function runVerticalSpread(): Promise<void> {
    await render(TRADER);
    const select = el.querySelector<HTMLSelectElement>('#obt-strategy')!;
    select.value = 'vertical_spread';
    select.dispatchEvent(new Event('change'));
    [...el.querySelectorAll('button')]
      .find((b) => b.textContent!.trim() === 'Run backtest')!
      .click();
    await settle();
  }

  it('leaves the run button off without the lab permission', async () => {
    await render(VIEWER);
    const run = [...el.querySelectorAll('button')].find(
      (b) => b.textContent!.trim() === 'Run backtest',
    )!;
    expect(run.disabled).toBe(true);
    expect(el.querySelector('app-permission-note')).not.toBeNull();
  });

  it('shows a passing result on market chains without the warning', async () => {
    await render(TRADER);
    const select = el.querySelector<HTMLSelectElement>('#obt-strategy')!;
    select.value = 'vertical_spread';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(el.textContent).toContain('This strategy has no parameters.');
    const run = [...el.querySelectorAll('button')].find(
      (b) => b.textContent!.trim() === 'Run backtest',
    )!;
    run.click();
    await settle();
    expect(el.textContent).toContain('Checks passed');
    expect(el.textContent).not.toContain('never evidence');
    expect(el.textContent).not.toContain('Not evidence yet');
    expect(el.querySelector('app-time-series-chart')).not.toBeNull();
    expect(el.querySelector('.checks')).toBeNull();
  });

  it('says a result on too few real quote days is not evidence yet', async () => {
    result = { ...result, evidence: false, real_quote_days: 12 };
    await runVerticalSpread();
    const note = el.querySelector('.callout[data-tone="warn"]');
    expect(note?.textContent).toContain(
      'Not evidence yet: this window holds 12 days of real option quotes, and a result needs 60.',
    );
  });

  it('shows buy and hold of the underlying beside the result', async () => {
    result = { ...result, benchmark: BENCHMARK };
    await runVerticalSpread();
    const bench = el.querySelector('.bench')!;
    expect(bench.textContent).toContain('Against buy and hold of AAPL.US');
    expect(bench.textContent).toContain('Buy and hold return');
    // 1.2 percent against 2.5 percent held: 1.3 points behind.
    expect(bench.textContent).toContain('-1.3');
    const view = fixture.componentInstance as unknown as {
      series(r: unknown): { id: string; color: string }[];
    };
    const lines = view.series({ ...BACKTEST, benchmark: BENCHMARK });
    expect(lines.map((l) => [l.id, l.color])).toEqual([
      ['equity', 'primary'],
      ['benchmark', 'muted'],
    ]);
    expect(view.series({ ...BACKTEST, benchmark: null }).map((l) => l.id)).toEqual(['equity']);
  });

  it('backtests the underlyings picked in the ticker field', async () => {
    await render(TRADER);
    expect(tickerChips(el, 'obt-underlyings')).toEqual([UNDERLYING.underlying]);
    const select = el.querySelector<HTMLSelectElement>('#obt-strategy')!;
    select.value = 'vertical_spread';
    select.dispatchEvent(new Event('change'));
    setTickers(fixture, 'obt-underlyings', ['AAPL.US', 'MSFT.US']);
    [...el.querySelectorAll('button')]
      .find((b) => b.textContent!.trim() === 'Run backtest')!
      .click();
    await tick(5);
    const post = await nextRequest(controller, '/api/options/backtests', 'POST');
    expect(post.request.body.underlyings).toEqual(['AAPL.US', 'MSFT.US']);
    respond(post);
    await settle();
  });

  it('asks for an underlying when the field is empty', async () => {
    await render(TRADER);
    setTickers(fixture, 'obt-underlyings', []);
    [...el.querySelectorAll('button')]
      .find((b) => b.textContent!.trim() === 'Run backtest')!
      .click();
    await tick(5);
    fixture.detectChanges();
    expect(el.querySelector('#obt-underlyings-error')?.textContent).toContain(
      'Name at least one underlying',
    );
    controller.expectNone((r) => r.method === 'POST');
  });
});
