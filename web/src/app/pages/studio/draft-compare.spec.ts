import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import { CATALOGUE } from '../../../testing/block-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { RSI_TEMPLATE_SPEC } from '../../../testing/studio-fixtures';
import type { DraftBacktestRow, Job } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { DraftCompare } from './draft-compare';
import { plainKind } from './block-names';
import { specLines } from './spec-words';

const URL = '/api/studio/drafts/draft_1/backtests';

function row(n: number): DraftBacktestRow {
  return {
    job_id: `job_${n}`,
    number: n,
    created_at: '2026-09-25T10:00:00Z',
    start: '2026-01-02',
    end: '2026-03-31',
    interval: '1d',
    tickers: 1,
    final_return: 0.01 * n,
    sharpe: n,
    max_drawdown: -0.1,
    trade_count: 4,
  };
}

function job(n: number, threshold: number): Job {
  const spec = structuredClone(RSI_TEMPLATE_SPEC) as Record<string, unknown>;
  const entry = spec['entry'] as { conditions: { right: { value: number } }[] };
  entry.conditions[0].right.value = threshold;
  return {
    id: `job_${n}`,
    kind: 'backtest',
    status: 'succeeded',
    progress: 1,
    params: { universe: ['AAPL.US'], strategy: { params: { spec } } },
    created_at: '2026-09-25T10:00:00Z',
    result: {
      strategy_id: 'rule',
      start: '2026-01-02',
      end: '2026-03-31',
      interval: '1d',
      equity: [
        { timestamp: '2026-01-02T00:00:00Z', value: 10_000 },
        { timestamp: '2026-03-31T00:00:00Z', value: 10_000 + 100 * n },
      ],
      final_return: 0.01 * n,
      cagr: 0.04 * n,
      sharpe: n,
      max_drawdown: -0.1,
      profit_factor: 1.2,
    },
  };
}

describe('specLines', () => {
  it('says the rules in words', () => {
    const lines = specLines(RSI_TEMPLATE_SPEC, plainKind);
    expect(lines.map((l) => l.label)).toEqual([
      'Buy when',
      'Sell when',
      'Ranked by',
      'Positions',
      'Stops',
    ]);
    expect(lines[0].text).toContain('30');
    expect(lines[0].text).toContain(' and ');
    expect(lines.every((l) => l.text !== '')).toBe(true);
  });
});

describe('DraftCompare', () => {
  let fixture: ComponentFixture<DraftCompare>;
  let http: HttpTestingController;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  async function open(rows: DraftBacktestRow[], tries: number): Promise<void> {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideFakeChart(new FakeChartEngine()),
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(DraftCompare);
    fixture.componentRef.setInput('draftId', 'draft_1');
    fixture.detectChanges();
    el = fixture.nativeElement;
    (await nextRequest(http, '/api/studio/blocks')).flush(CATALOGUE);
    (await nextRequest(http, URL)).flush({
      items: rows,
      total: rows.length,
      limit: 50,
      offset: 0,
      n_backtests: rows.length,
      n_lab_trials: tries - rows.length,
      n_tries: tries,
    });
    await settle();
  }

  it('compares the newest backtest with the one before, each Sharpe with its tries', async () => {
    await open([row(3), row(2), row(1)], 23);
    (await nextRequest(http, '/api/jobs/job_2')).flush(job(2, 30));
    (await nextRequest(http, '/api/jobs/job_3')).flush(job(3, 25));
    await settle();
    expect([...el.querySelectorAll('thead th')].map((t) => t.textContent!.trim())).toEqual([
      'A: Backtest 2',
      'B: Backtest 3',
    ]);
    const sharpe = [...el.querySelectorAll('tbody tr')].find((t) =>
      t.querySelector('th')?.textContent?.includes('Sharpe'),
    )!;
    expect([...sharpe.querySelectorAll('td')].map((t) => t.textContent!.trim())).toEqual([
      '2 (23 tries)',
      '3 (23 tries)',
    ]);
    const differs = [...el.querySelectorAll('tr.differs th')].map((t) => t.textContent!);
    expect(differs).toHaveLength(1);
    expect(differs[0]).toContain('Buy when');

    const select = el.querySelector<HTMLSelectElement>('#cmp-a')!;
    select.value = 'job_1';
    select.dispatchEvent(new Event('change'));
    await settle();
    (await nextRequest(http, '/api/jobs/job_1')).flush(job(1, 25));
    http.match('/api/jobs/job_3').forEach((r) => r.flush(job(3, 25)));
    await settle();
    expect(el.querySelector('thead th')!.textContent).toContain('A: Backtest 1');
    http.verify();
  });

  it('asks for a second backtest when there is only one', async () => {
    await open([row(1)], 1);
    expect(el.textContent).toContain('Run two backtests of this draft');
    expect(el.querySelector('app-compare-results')).toBeNull();
    http.verify();
  });
});
