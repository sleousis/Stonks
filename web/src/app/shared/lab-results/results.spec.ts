import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import { tick } from '../../../testing/http';
import {
  BACKTEST_RESULT,
  BACKTEST_RESULT_FULL,
  LAB_RUN_VIEW,
  LAB_RUN_VIEW_FULL,
} from '../../../testing/lab-fixtures';
import { BacktestResultView, chartTime, drawdownSeries } from './backtest-result';
import { LabRunResultView, formatMetric } from './lab-run-result';
import { figureNote, headlineFigures, rebase, tradeFigures } from './result-figures';

function tiles(el: HTMLElement): Record<string, string> {
  return Object.fromEntries(
    [...el.querySelectorAll('app-stat-tile')].map((t) => [
      t.querySelector('.label')!.textContent!.trim(),
      t.querySelector('.value')!.textContent!.trim(),
    ]),
  );
}

describe('BacktestResultView', () => {
  it('computes drawdown from the running peak', () => {
    expect(drawdownSeries([100, 110, 99, 121])).toEqual([0, 0, 99 / 110 - 1, 0]);
    expect(chartTime('2026-01-02T00:00:00', '1d')).toBe('2026-01-02');
    expect(chartTime('2026-01-02T14:30:00', '5m')).toBe('2026-01-02T14:30:00');
  });

  it('renders metric tiles and an equity + drawdown chart', async () => {
    const engine = new FakeChartEngine();
    TestBed.configureTestingModule({ providers: [provideFakeChart(engine)] });
    const fixture = TestBed.createComponent(BacktestResultView);
    fixture.componentRef.setInput('result', BACKTEST_RESULT);
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;

    expect(tiles(el)).toEqual({
      'Total return': '+4.20%',
      CAGR: '+18.00%',
      Sharpe: '1.35',
      'Max drawdown': '-5.00%',
      'Profit factor': '1.8',
    });
    expect(el.textContent).toContain('$10,000.00 to $10,420.00');

    const [equity, drawdown] = engine.last!;
    expect(equity).toMatchObject({ id: 'equity', color: 'primary', kind: 'line' });
    expect(equity.points.map((p) => p.time)).toEqual([
      '2026-01-02',
      '2026-01-05',
      '2026-01-06',
      '2026-01-07',
    ]);
    expect(drawdown).toMatchObject({ id: 'drawdown', color: 'loss', kind: 'area', pane: 1 });
    expect(drawdown.points[2].value).toBeCloseTo(-0.05);
  });

  it('stands next to the equal-weight universe too (REQ-STRAT-STUDIO-24)', async () => {
    TestBed.configureTestingModule({ providers: [provideFakeChart()] });
    const fixture = TestBed.createComponent(BacktestResultView);
    const ew = {
      ...BACKTEST_RESULT_FULL.benchmark!,
      name: 'EW',
      spec: 'EW',
      members: ['A.US', 'B.US'],
      excess_cagr: 0.031,
    };
    fixture.componentRef.setInput('result', { ...BACKTEST_RESULT_FULL, equal_weight: ew });
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const section = el.querySelector('[aria-labelledby="bt-ew-title"]')!;
    expect(section.textContent).toContain('Against the equal-weight universe');
    expect(section.textContent).toContain('Equal-weight universe (2 tickers)');
    expect(section.textContent).toContain('+3.10%');
    expect(el.textContent).toContain('Against the benchmark');

    fixture.componentRef.setInput('result', { ...BACKTEST_RESULT_FULL, equal_weight: null });
    fixture.detectChanges();
    expect(el.querySelector('[aria-labelledby="bt-ew-title"]')).toBeNull();
  });

  it('labels a backtest as simulated research, never brass or a money stamp (LAB-UI-4)', async () => {
    const engine = new FakeChartEngine();
    TestBed.configureTestingModule({ providers: [provideFakeChart(engine)] });
    const fixture = TestBed.createComponent(BacktestResultView);
    fixture.componentRef.setInput('result', BACKTEST_RESULT_FULL);
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const line = el.querySelector('app-research-only')!.textContent!;
    expect(line).toContain('Simulated research, nothing trades.');
    // REQ-LAB-UI-5: hypothetical, modelled costs, no promise.
    expect(line).toContain('hypothetical');
    expect(line).toContain('do not promise future returns');
    expect(el.querySelector('app-mode-stamp')).toBeNull();
    expect(engine.last!.map((series) => series.color)).not.toContain('brass');
  });

  it('sums up a minute backtest with more points than a call can take', async () => {
    TestBed.configureTestingModule({ providers: [provideFakeChart()] });
    const fixture = TestBed.createComponent(BacktestResultView);
    const equity = Array.from({ length: 200_000 }, (_, i) => ({
      timestamp: new Date(Date.UTC(2025, 0, 2) + i * 60_000).toISOString().slice(0, 19),
      value: 10_000 + (i % 100),
    }));
    fixture.componentRef.setInput('result', {
      ...BACKTEST_RESULT,
      interval: '1m',
      equity,
      drawdown: undefined,
      benchmark_equity: null,
    });
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    expect((fixture.nativeElement as HTMLElement).textContent).toContain('Worst drawdown');
  });

  it('shows trades when the result carries them', () => {
    TestBed.configureTestingModule({ providers: [provideFakeChart()] });
    const fixture = TestBed.createComponent(BacktestResultView);
    fixture.componentRef.setInput('result', { ...BACKTEST_RESULT, trade_count: 14 });
    fixture.detectChanges();
    expect(tiles(fixture.nativeElement)['Trades']).toBe('14');
  });
});

function figures(section: Element | null): Record<string, string> {
  if (!section) throw new Error('section missing');
  return Object.fromEntries(
    [...section.querySelectorAll('dl > div')].map((d) => [
      d.querySelector('dt')!.textContent!.trim(),
      d.querySelector('dd')!.textContent!.trim(),
    ]),
  );
}

describe('the days a backtest covers (U-17)', () => {
  it('names the days it has prices for, not the days it asked for', async () => {
    TestBed.configureTestingModule({ providers: [provideFakeChart(new FakeChartEngine())] });
    const fixture = TestBed.createComponent(BacktestResultView);
    fixture.componentRef.setInput('result', {
      ...BACKTEST_RESULT,
      start: '2021-12-31',
      end: '2026-12-31',
      equity: [
        { timestamp: '2025-05-22T00:00:00', value: 100 },
        { timestamp: '2026-12-30T00:00:00', value: 101 },
      ],
    });
    await fixture.whenStable();
    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('2025-05-22 to 2026-12-30');
    expect(text).not.toContain('2021-12-31');
  });
});

describe('BacktestResultView with Phase 9 figures', () => {
  async function render() {
    const engine = new FakeChartEngine();
    TestBed.configureTestingModule({ providers: [provideFakeChart(engine)] });
    const fixture = TestBed.createComponent(BacktestResultView);
    fixture.componentRef.setInput('result', BACKTEST_RESULT_FULL);
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    return { el: fixture.nativeElement as HTMLElement, engine };
  }

  it('shows risk and trade figures, nulls as the empty mark', async () => {
    const { el } = await render();
    expect(tiles(el)['Trades']).toBe('12');
    expect(figures(el.querySelector('[aria-labelledby="bt-risk-title"]'))).toEqual({
      Sortino: '2.1',
      Calmar: '–Not available',
      'Ulcer index': '0.012',
      'VaR 95%': '-2.10%',
      'ES 95%': '–Not available',
      'Longest drawdown': '3 bars',
    });
    expect(figures(el.querySelector('[aria-labelledby="bt-trades-title"]'))).toEqual({
      Trades: '12 + 1 open',
      'Win rate': '58.33%',
      Expectancy: '+$36.67',
      'Payoff ratio': '–Not available',
      'Avg holding time': '4.5 bars',
      Turnover: '6.2×',
      'Cost drag': '0.31%',
    });
  });

  it('names the fee schedule and shows the cost in money and per cent', async () => {
    const { el } = await render();
    const costs = el.querySelector('app-backtest-costs')!;
    expect(costs.querySelector('h3')?.textContent).toBe('Trading costs');
    expect(costs.querySelector('p')?.textContent).toBe('Charged with IBKR tiered fees.');
    expect(figures(costs)).toEqual({
      'Total cost': '$42.00',
      Fees: '$30.50',
      'Spread and price impact': '$11.50',
    });
    expect(costs.querySelector('dd.note')?.textContent).toContain('0.42% of the starting cash');
  });

  it('gives every figure its period, and a missing one its reason (REQ-LAB-UI-12)', async () => {
    const { el } = await render();
    const notes = (title: string) =>
      Object.fromEntries(
        [...el.querySelectorAll(`[aria-labelledby="${title}"] dl > div`)].map((d) => [
          d.querySelector('dt')!.textContent!.trim(),
          d.querySelector('dd.note')?.textContent!.trim(),
        ]),
      );
    const risk = notes('bt-risk-title');
    expect(risk['Sortino']).toBe('per year');
    expect(risk['Calmar']).toBe('It never dropped');
    expect(risk['VaR 95%']).toBe('per bar');
    expect(risk['ES 95%']).toBe('Not enough data to work it out');
    const bench = notes('bt-bench-title');
    expect(bench['Excess CAGR']).toBe('per year');
    const trades = notes('bt-trades-title');
    expect(trades['Payoff ratio']).toBe('No losing trade to compare with');
    for (const note of [risk, bench, trades].flatMap((n) => Object.values(n)))
      expect(note).toBeTruthy();
    const tile = (label: string) =>
      [...el.querySelectorAll('app-stat-tile')].find(
        (n) => n.querySelector('.label')!.textContent!.trim() === label,
      )!;
    expect(tile('Sharpe').querySelector('.detail')!.textContent).toBe('per year, 1 setting tried');
    expect(tile('CAGR').querySelector('.detail')!.textContent).toBe('per year');
    // The chart's text alternative carries the window dates (REQ-LAB-UI-11).
    expect(el.textContent).toContain('Equity from 2026-01-02 to 2026-01-07');
  });

  it('a backtest that never moved has no Sharpe, never a 0 (REQ-LAB-UI-12)', () => {
    const flat = {
      ...BACKTEST_RESULT_FULL,
      sharpe: 0,
      sortino: 0,
      equity: BACKTEST_RESULT.equity.map((p) => ({ ...p, value: 10_000 })),
      trade_stats: { ...BACKTEST_RESULT_FULL.trade_stats!, n_trades: 0, win_rate: 0 },
    };
    const sharpe = headlineFigures(flat).find((f) => f.label === 'Sharpe')!;
    expect([sharpe.value, figureNote(sharpe)]).toEqual(['–', 'The value never moved']);
    const wins = tradeFigures(flat.trade_stats, 'USD').find((f) => f.label === 'Win rate')!;
    expect([wins.value, figureNote(wins)]).toEqual(['–', 'No closed trade']);
  });

  it('compares with the benchmark, both rebased to 100 on one chart', async () => {
    const { el, engine } = await render();
    const bench = figures(el.querySelector('[aria-labelledby="bt-bench-title"]'));
    expect(bench['Excess CAGR']).toBe('+3.10%');
    expect(bench['Alpha']).toBe('+5.20%');
    expect(bench['Beta']).toBe('0.8');
    expect(bench['Information ratio']).toBe('–Not available');
    expect(bench['Up capture']).toBe('1.1×');
    expect(bench['Down capture']).toBe('0.7×');
    expect(el.textContent).toContain('SPY.US');

    const [equity, benchmark, drawdown] = engine.last!;
    expect(equity).toMatchObject({ id: 'equity', format: 'number' });
    expect(equity.points[0].value).toBe(100);
    expect(equity.points[3].value).toBeCloseTo(104.2);
    expect(benchmark).toMatchObject({ id: 'benchmark', color: 'muted' });
    expect(benchmark.pane).toBeUndefined();
    expect(benchmark.points[3].value).toBeCloseTo(102);
    // The API's drawdown series is used as sent.
    expect(drawdown.points[3].value).toBeCloseTo(-0.0076);
    expect(rebase([{ timestamp: 't', value: 0 }])).toEqual([100]);
  });

  it('says when there is no benchmark or trade statistics', async () => {
    TestBed.configureTestingModule({ providers: [provideFakeChart()] });
    const fixture = TestBed.createComponent(BacktestResultView);
    fixture.componentRef.setInput('result', BACKTEST_RESULT);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('No benchmark for this run');
    expect(el.textContent).toContain('No trade statistics');
    expect(figures(el.querySelector('[aria-labelledby="bt-risk-title"]'))['Sortino']).toBe(
      '–Not available',
    );
    expect(el.querySelector('.no-trades')).toBeNull();
  });

  it('says why a backtest traded nothing (REQ-LAB-RUN-20)', () => {
    TestBed.configureTestingModule({ providers: [provideFakeChart()] });
    const fixture = TestBed.createComponent(BacktestResultView);
    fixture.componentRef.setInput('result', {
      ...BACKTEST_RESULT,
      trade_count: 0,
      no_trades: {
        code: 'outside_universe',
        params: { strategy: 'dual_momentum', tickers: 'SPY.US, AGG.US' },
        message: 'unused: the console words the code itself',
      },
    });
    fixture.detectChanges();
    const why = (fixture.nativeElement as HTMLElement).querySelector('.no-trades');
    expect(why?.getAttribute('role')).toBe('status');
    expect(why?.textContent).toContain('Why nothing traded');
    expect(why?.textContent).toContain(
      "Dual momentum trades only SPY.US, AGG.US, and none of them is in this backtest's universe.",
    );
  });
});

describe('LabRunResultView', () => {
  function render(view = LAB_RUN_VIEW, fetched: boolean | null = null) {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(LabRunResultView);
    fixture.componentRef.setInput('result', view);
    fixture.componentRef.setInput('fetched', fetched);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('renders the verdict, best score and best params', () => {
    const el = render();
    expect(tiles(el)).toEqual({
      // Older results carry no counts.
      'Settings tried': '–Not available',
      'Settings tried in all runs': '–Not available',
    });
    // The tuned score is muted detail, never a headline figure (ux-ease flow 4).
    expect(el.querySelector('.best-score')!.textContent!.trim()).toBe(
      'Best score on past data (tuned): 1.12 (tries not known)',
    );
    // One plain verdict, naming what failed. No Status tile repeats it.
    const plain = el.querySelector('.plain')!.textContent!;
    expect(plain).toContain('Did not hold up.');
    expect(plain).toContain('It failed 1 of 3 robustness tests (Rolling retest)');
    // The bold lead says it once: the sentence does not repeat it.
    expect(plain).not.toContain('It did not hold up');
    expect(el.textContent).not.toContain('trial');
    const params = [...el.querySelectorAll('.params div')].map((d) =>
      [d.querySelector('dt')!.textContent!.trim(), d.querySelector('dd')!.textContent!.trim()].join(
        ' ',
      ),
    );
    expect(params).toEqual(['Lookback days 60', 'Mode slow', 'Long only true']);
  });

  it('shows its window, its counts beside the score and why a figure is missing (REQ-LAB-UI-12, LEDG-8)', () => {
    const el = render({
      ...LAB_RUN_VIEW,
      n_trials_run: 20,
      n_trials_class: 140,
      start: '2025-01-01',
      end: '2026-01-01',
      validation_start: '2025-10-01',
      validation_end: '2026-01-01',
    });
    expect(el.querySelector('.best-score')!.textContent).toContain('1.12 (140 tries)');
    expect(el.querySelector('.window')!.textContent).toBe(
      'Data from 2025-01-01 to 2026-01-01. The search never saw 2025-10-01 to 2026-01-01.',
    );
    expect(el.querySelector('.units')!.textContent).toContain('per year');
    expect(el.querySelector('dd.why')!.textContent).toBe('Not enough data to work it out');
  });

  it('a run with no score says so, never 0', () => {
    const el = render({ ...LAB_RUN_VIEW, best_score: null });
    expect(el.querySelector('.best-score')!.textContent).toContain(
      'not available, no setting ran to a score',
    );
  });

  it('labels a lab run as simulated research with no PAPER or LIVE stamp (LAB-UI-4)', () => {
    const el = render();
    expect(el.querySelector('app-research-only')!.textContent).toContain('Simulated research');
    expect(el.querySelector('app-mode-stamp')).toBeNull();
  });

  it('shows preflight warnings when the run has any, and nothing when it has none', () => {
    expect(render().querySelector('app-preflight-issues')).toBeNull();
    TestBed.resetTestingModule();
    const el = render({
      ...LAB_RUN_VIEW,
      preflight: {
        ok: true,
        skipped: false,
        issues: [
          {
            code: 'survivorship_bias',
            severity: 'warning',
            message: 'The list has no dated spans.',
            details: { tickers: ['AAPL.US', 'MSFT.US'] },
          },
        ],
      },
    });
    const issue = el.querySelector('app-preflight-issues .issue')!;
    expect(issue.textContent).toContain('Survivorship bias');
    expect(issue.textContent).toContain('The list has no dated spans.');
    expect(issue.textContent).toContain('Tickers: AAPL.US, MSFT.US');
    expect(issue.querySelector('app-status-pill')!.textContent!.trim()).toBe('Warning');
  });

  it('says when the search sampled a grid larger than its budget (REQ-LAB-TUNE-10)', () => {
    expect(render().querySelector('.search-note')).toBeNull();
    TestBed.resetTestingModule();
    const note =
      'The grid has 625 settings, more than the budget of 20, so the search tried a seeded sample of 20 of them.';
    const el = render({ ...LAB_RUN_VIEW, search_note: note });
    const shown = el.querySelector('.search-note')!.textContent!;
    expect(shown).toContain('How the search ran:');
    expect(shown).toContain(note);
  });

  it('renders one pass/fail row per survival test with a plain reason and figures', () => {
    const el = render();
    const rows = [...el.querySelectorAll('.test')];
    // A failed run leads with what failed (ux-ease flow 4).
    expect(rows.map((r) => r.querySelector('.test-name')!.textContent!.trim())).toEqual([
      'Rolling retest',
      'Out of sample',
      'Shuffled prices',
    ]);
    // Each test says what it guards against.
    expect(rows[1].querySelector('.hint')!.textContent).toContain('Guards against');
    expect(rows.map((r) => r.querySelector('app-status-pill')!.textContent!.trim())).toEqual([
      'Failed',
      'Passed',
      'Passed',
    ]);
    expect(rows[0].classList).toContain('failed');
    expect(rows[0].textContent).toContain('Retests that made money');
    expect(rows[1].textContent).toContain('Score on unseen data');
    expect(rows[0].textContent).toContain('25.00%');
    // One sentence on why, never the raw notes.
    expect(rows[0].querySelector('.reason')!.textContent).toBe(
      'It stopped working when retested on later slices of time.',
    );
    expect(rows[0].textContent).not.toContain('1 of 4 folds positive.');
    expect(rows[2].textContent).toContain('0.02');
  });

  it('a failed verdict leads: verdict heading, failed tests, then the figures', () => {
    const el = render();
    const heading = el.querySelector<HTMLElement>('.plain-verdict #lab-verdict')!;
    expect(heading.tagName).toBe('H3');
    expect(heading.textContent!.trim()).toBe('Did not hold up.');
    // Focusable from code only, so the page can move focus to it.
    expect(heading.getAttribute('tabindex')).toBe('-1');
    const order = [...el.querySelectorAll('.plain-verdict, .survival, .summary')].map(
      (n) => n.classList[0],
    );
    expect(order).toEqual(['plain', 'survival', 'summary']);
  });

  it('a passed verdict keeps the figures first', () => {
    const el = render({
      ...LAB_RUN_VIEW,
      verdict: 'pass',
      survival_reports: LAB_RUN_VIEW.survival_reports.map((r) => ({ ...r, passed: true })),
    });
    const order = [...el.querySelectorAll('.plain-verdict, .survival, .summary')].map(
      (n) => n.classList[0],
    );
    expect(order).toEqual(['plain', 'summary', 'survival']);
  });

  it('says missing prices were fetched only when the data job wrote rows', () => {
    const run = { ...LAB_RUN_VIEW, ensure_job_id: 'job_e' };
    expect(render(run, null).querySelector('.data-job')).toBeNull();
    TestBed.resetTestingModule();
    expect(render(run, false).querySelector('.data-job')).toBeNull();
    TestBed.resetTestingModule();
    expect(render(run, true).querySelector('.data-job')!.textContent).toContain(
      'Missing prices were fetched first',
    );
  });

  it('links a registered strategy', () => {
    const el = render({ ...LAB_RUN_VIEW, verdict: 'pass', registered_strategy_id: 'momentum-7' });
    expect(el.querySelector('.plain')!.textContent).toContain('Held up.');
    const link = el.querySelector<HTMLAnchorElement>('.registered a')!;
    expect(el.querySelector('.registered')!.textContent).toContain('Put on trial as');
    expect(link.textContent).toBe('momentum-7');
    expect(link.getAttribute('href')).toBe('/strategies/momentum-7');
  });

  it('formats metrics by kind', () => {
    expect(formatMetric('oos_return', 0.1)).toBe('10.00%');
    expect(formatMetric('p_value', 0.01234)).toBe('0.012');
    expect(formatMetric('n_splits', 4)).toBe('4');
    expect(formatMetric('score', null)).toBe('–');
    expect(formatMetric('p95_max_dd', 0.18)).toBe('18.00%');
    expect(formatMetric('return_to_dd', 2.4)).toBe('2.4×');
    expect(formatMetric('break_even_multiple', 4.5)).toBe('4.5×');
    expect(formatMetric('used_realistic_costs', 1)).toBe('Yes');
  });

  it('shows the settings tried, the benchmark and the deciding figures of each test', () => {
    const el = render(LAB_RUN_VIEW_FULL);
    const t = tiles(el);
    expect(t['Settings tried']).toBe('40');
    expect(t['Settings tried in all runs']).toBe('180');
    const bench = el.querySelector('[aria-labelledby="lr-bench-title"]')!;
    const headline = figures(bench.querySelector('app-figure-grid'));
    expect(Object.keys(headline)).toEqual(['Benchmark yearly return', 'Benchmark worst drop']);
    // The other figures fold away under All figures.
    expect(bench.querySelector('details')!.textContent).toContain('Excess CAGR');
    expect(bench.querySelector('details')!.textContent).toContain('+3.10%');

    // The failed test leads (Picked the luckiest setting), then the rest in order.
    const rows = [...el.querySelectorAll('.test')];
    expect(rows[1].querySelector(':scope > dl')!.textContent).toContain('Deflated Sharpe');
    expect(rows[1].querySelector(':scope > dl')!.textContent).toContain('0.971');
    expect(rows[0].querySelector(':scope > dl')!.textContent).toContain(
      'Chance the best setting was luck',
    );
    expect(rows[0].querySelector(':scope > dl')!.textContent).toContain('Not available');
    expect(rows[2].querySelector(':scope > dl')!.textContent).toContain('Bad case worst drop');
    expect(rows[2].querySelector(':scope > dl')!.textContent).toContain('18.00%');
    expect(rows[3].querySelector(':scope > dl')!.textContent).toContain('Costs it can bear');
    expect(rows[3].querySelector(':scope > dl')!.textContent).toContain('Sharpe at 2× costs');
    expect(rows[4].querySelector(':scope > dl')!.textContent).toContain(
      'Share of past return kept',
    );
    expect(rows[4].querySelector(':scope > dl')!.textContent).toContain('0.72');
    // Secondary figures are folded away.
    expect(rows[1].querySelector('details')?.textContent).toContain('Sharpe variance');
  });
});
