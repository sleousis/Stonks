import { NA } from '../../shared/metrics';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import { CATALOGUE } from '../../../testing/block-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { CATALOG, MOMENTUM } from '../../../testing/lab-fixtures';
import type { LedgerRunDetail } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { LabComparePage } from './lab-compare.page';
import { LAB_OBJECTIVES } from './lab-test-fixtures';

function detail(id: string, over: Partial<LedgerRunDetail> = {}): LedgerRunDetail {
  return {
    id,
    strategy_class: MOMENTUM.class_path,
    hypothesis: null,
    premortem: null,
    tuner: 'random',
    objective: 'sharpe',
    budget: 20,
    seed: 0,
    started_at: '2026-09-25T10:00:00Z',
    finished_at: '2026-09-25T10:05:00Z',
    verdict: 'fail',
    n_trials: 20,
    n_failed: 0,
    robustness: 'did_not_survive',
    trials_ran: 20,
    trials_errored: 0,
    best_score: 0.8,
    universe_id: null,
    tickers: 2,
    interval: '1d',
    start: '2025-10-01',
    end: '2026-04-01',
    n_trials_class: 140,
    trials: [],
    best_params: { lookback_days: 20 },
    outcome: {
      survival_reports: [{ test_id: 'oos', passed: false, notes: '', metrics: {} }],
      benchmark: null,
      validation_return: 0.1,
      validation_sharpe: 1.1,
      validation_max_drawdown: -0.2,
      equity: [
        { timestamp: '2026-02-01T00:00:00Z', value: 100 },
        { timestamp: '2026-04-01T00:00:00Z', value: 110 },
      ],
      benchmark_equity: [],
    },
    ...over,
  };
}

describe('LabComparePage', () => {
  let fixture: ComponentFixture<LabComparePage>;
  let http: HttpTestingController;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  async function open(runs: LedgerRunDetail[], a?: string): Promise<void> {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideFakeChart(new FakeChartEngine()),
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(LabComparePage);
    if (a) fixture.componentRef.setInput('a', a);
    fixture.detectChanges();
    el = fixture.nativeElement;
    (await nextRequest(http, '/api/studio/blocks')).flush(CATALOGUE);
    (await nextRequest(http, '/api/catalog/strategies')).flush(CATALOG);
    (await nextRequest(http, '/api/lab/ledger')).flush({
      items: runs,
      total: runs.length,
      limit: 100,
      offset: 0,
    });
    await settle();
  }

  const cells = (label: string) =>
    [...el.querySelectorAll('tbody tr')]
      .filter((t) => t.querySelector('th')?.textContent?.trim().startsWith(label))
      .map((t) => [...t.querySelectorAll('td')].map((c) => c.textContent!.trim()));

  it('puts settings, trial counts and test results of two runs side by side', async () => {
    const one = detail('lab_1');
    const two = detail('lab_2', {
      best_params: { lookback_days: 60 },
      outcome: {
        ...detail('x').outcome!,
        validation_sharpe: 0.5,
        survival_reports: [
          { test_id: 'oos', passed: true, notes: '', metrics: {} },
          { test_id: 'mcpt', passed: true, notes: '', metrics: {} },
        ],
      },
    });
    const other = detail('lab_3', { strategy_class: 'a.b:Other' });
    // lab_3 is newer, but lab_2 is the same strategy as lab_1
    await open([other, two, one], 'lab_1');
    (await nextRequest(http, '/api/lab/ledger/lab_1')).flush(one);
    (await nextRequest(http, '/api/lab/ledger/lab_2')).flush(two);
    await settle();
    http.match('/api/lab/objectives').forEach((r) => r.flush(LAB_OBJECTIVES));
    await settle();

    expect(cells('Lookback days')).toEqual([['20', '60']]);
    expect(cells('Settings tried')).toEqual([
      ['20', '20'],
      ['140', '140'],
    ]);
    expect(cells('Sharpe')).toEqual([
      ['1.1 (140 tries)', '0.5 (140 tries)'],
      // the haircut: these stored outcomes predate it (REQ-LAB-SURV-15)
      [`${NA}Not available`, `${NA}Not available`],
    ]);
    const text = el.querySelector('app-compare-results')!.textContent!;
    expect(text).toContain('Not run'); // mcpt ran in one of them only
    expect(text).toContain('Passed');
    expect(text).toContain('Failed');
    expect(el.querySelector('.note')).toBeNull();
    http.verify();
  });

  it('says why an old run has no results, and when the dates differ', async () => {
    const one = detail('lab_1');
    const old = detail('lab_2', { outcome: null, best_params: null, end: '2025-12-31' });
    await open([one, old]);
    (await nextRequest(http, '/api/lab/ledger/lab_2')).flush(old);
    (await nextRequest(http, '/api/lab/ledger/lab_1')).flush(one);
    await settle();
    const note = el.querySelector('.note')!.textContent!;
    expect(note).toContain('cover different dates');
    expect(note).toContain('has no test results or curve');
  });

  it('names two runs of the same minute apart, everywhere (U-24)', async () => {
    const one = detail('lab_1', { started_at: '2026-09-25T10:00:05Z' });
    const two = detail('lab_2', {
      started_at: '2026-09-25T10:00:40Z',
      best_params: { lookback_days: 60 },
    });
    await open([two, one], 'lab_1');
    (await nextRequest(http, '/api/lab/ledger/lab_1')).flush(one);
    (await nextRequest(http, '/api/lab/ledger/lab_2')).flush(two);
    await settle();
    const options = [...el.querySelectorAll('#cmp-a option')].map((o) => o.textContent!.trim());
    expect(options[0]).toMatch(/run 2 of 2$/);
    expect(options[1]).toMatch(/run 1 of 2$/);
    const heads = [...el.querySelectorAll('thead th')].map((h) => h.textContent!.trim());
    expect(heads).toEqual([`A: ${options[1]}`, `B: ${options[0]}`]);
    expect(el.querySelector('.differences')?.textContent).toBe('A and B differ in: Lookback days.');
  });

  it('keeps a picked run in the address', async () => {
    const runs = [detail('lab_1'), detail('lab_2'), detail('lab_3')];
    await open(runs);
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const select = el.querySelector<HTMLSelectElement>('#cmp-a')!;
    select.value = 'lab_3';
    select.dispatchEvent(new Event('change'));
    expect(navigate).toHaveBeenCalledWith(
      [],
      expect.objectContaining({ queryParams: { a: 'lab_3', b: 'lab_1' } }),
    );
  });

  it('needs two runs', async () => {
    await open([detail('lab_1')]);
    expect(el.textContent).toContain('Nothing to compare yet');
    http.verify();
  });
});
