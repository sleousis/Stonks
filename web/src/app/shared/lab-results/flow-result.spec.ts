import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { FlowNext, FlowResultView, FlowVerdict } from '../../api/models';
import { activeFormat, browserFormat } from '../../core/format/format';
import { GLOSSARY } from '../../core/help/glossary';
import { activeLanguage } from '../../core/i18n/language';
import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import { flowSummary, tooFewSummary } from '../../../testing/flow-fixtures';
import { tick } from '../../../testing/http';
import { BACKTEST_RESULT_FULL, LAB_RUN_VIEW_FULL } from '../../../testing/lab-fixtures';
import { BacktestResultView } from './backtest-result';
import { FlowResult } from './flow-result';
import { NEXT_BUTTONS, NEXT_TEXTS, VERDICT_TEXTS, honestLines, verdictText } from './flow-words';
import { LabRunResultView } from './lab-run-result';
import { TOO_FEW } from './result-figures';

const words = (el: Element | null | undefined) =>
  (el?.textContent ?? '').replace(/\s+/g, ' ').trim();

describe('FlowResult', () => {
  let engine: FakeChartEngine;

  beforeEach(() => {
    engine = new FakeChartEngine();
    TestBed.configureTestingModule({ providers: [provideFakeChart(engine), provideRouter([])] });
  });

  async function render(summary: FlowResultView, inputs: Record<string, unknown> = {}) {
    const fixture = TestBed.createComponent(FlowResult);
    fixture.componentRef.setInput('summary', summary);
    for (const [k, v] of Object.entries(inputs)) fixture.componentRef.setInput(k, v);
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    return { fixture, el, part: (name: string) => el.querySelector(`[data-part="${name}"]`)! };
  }

  it('keeps one order: verdict, chart, figures, trades, honesty, next, the rest (REQ-FLOW-TEST-8)', async () => {
    const { el, part } = await render(flowSummary());
    expect([...el.querySelectorAll('[data-part]')].map((n) => n.getAttribute('data-part'))).toEqual(
      ['verdict', 'chart', 'figures', 'trades', 'honest', 'next', 'more'],
    );
    expect(words(part('verdict'))).toContain('This made less than simply holding the same stocks.');
    // Three figures, and the Sharpe only under the fold.
    const tiles = [...part('figures').querySelectorAll('app-stat-tile')];
    expect(tiles.map((n) => words(n.querySelector('.label')))).toEqual([
      'Made',
      'Worst drop',
      'Finished trades',
    ]);
    expect((part('more') as HTMLDetailsElement).open).toBe(false);
    const before = [...el.children].slice(0, -1).map(words).join(' ');
    expect(before).not.toContain('Sharpe');
  });

  it('offers "Why did it buy this?" on each trade only where the page can show it (REQ-FLOW-TRACE-2)', async () => {
    const plain = await render(flowSummary());
    expect(plain.el.querySelector('.trades .why')).toBeNull();
    const { fixture, el } = await render(flowSummary(), { explains: true });
    const asked: string[] = [];
    fixture.componentInstance.why.subscribe((x) => asked.push(x.ticker));
    const button = el.querySelector<HTMLButtonElement>('.trades .why')!;
    expect(words(button)).toBe('Why did it buy this?');
    expect(button.getAttribute('aria-label')).toContain('Why did it buy');
    button.click();
    expect(asked).toHaveLength(1);
  });

  it('draws the strategy with both ways of holding, from 100, never brass', async () => {
    await render(flowSummary());
    expect(engine.last!.map((s) => [s.id, s.points[0].value])).toEqual([
      ['strategy', 100],
      ['names', 100],
      ['market', 100],
    ]);
    expect(engine.last!.map((s) => s.color)).not.toContain('brass');
  });

  it('puts every figure beside both ways of holding (REQ-FLOW-HONEST-12)', async () => {
    const { el, part } = await render(flowSummary());
    const [made, drop] = [...part('figures').querySelectorAll('.detail')].map(words);
    expect(made).toBe('Holding the same stocks: +30.00%. Holding SPY.US: +25.00%');
    expect(drop).toBe('Holding the same stocks: -20.00%. Holding SPY.US: -15.00%');
    const rows = [...el.querySelectorAll('.beside dl')];
    expect(rows.map((r) => words(r.querySelector('dt')))).toEqual([
      'Made',
      'Worst drop',
      'Yearly return',
      'Sharpe',
      'Sortino',
      'Calmar',
    ]);
    for (const row of rows)
      expect([...row.querySelectorAll('.who')].map(words)).toEqual([
        'Your strategy',
        'Holding the same stocks',
        'Holding SPY.US',
      ]);
    expect(words(part('more'))).toContain('Holding is shown without trading costs');
  });

  it('gives no yearly figure when the trades are too few (REQ-FLOW-HONEST-10)', async () => {
    const { el, part } = await render(tooFewSummary());
    expect(words(part('verdict'))).toContain(
      'Too few trades to judge. Finished: 12. Months tested: 5.',
    );
    const row = (name: string) =>
      [...el.querySelectorAll('.beside dl')].find((r) => words(r.querySelector('dt')) === name)!;
    // Said once per figure, not once per line of holding.
    for (const name of ['Yearly return', 'Sharpe', 'Sortino', 'Calmar'])
      expect([...row(name).querySelectorAll('dd')].map(words)).toEqual([TOO_FEW]);
    expect([...row('Made').querySelectorAll('dd')]).toHaveLength(3);
    expect(words(part('figures'))).toContain('+10.00%');
  });

  it('compares with luck in words, never as a chance in percent (REQ-FLOW-HONEST-11)', async () => {
    const { part } = await render(
      flowSummary({ verdict: { code: 'within_luck', params: { tries: 20 }, message: '' } }),
    );
    expect(words(part('verdict'))).toBe(
      'Better than holding, but 20 rules with no skill would show one this good. This is probably luck.',
    );
    expect(words(part('more'))).toContain(
      'Its Sharpe is 0.7. The best of 20 rules with no skill would show about 0.85',
    );
    expect(GLOSSARY.luck_check.short).toContain('unrelated');
    for (const text of Object.values(VERDICT_TEXTS)) expect(text).not.toContain('%');
  });

  it('says checks, tunable numbers and the last day, each with help (REQ-FLOW-HONEST-5)', async () => {
    const { part } = await render(flowSummary());
    expect(words(part('honest'))).toContain('This strategy was checked 3 times so far.');
    expect(words(part('honest'))).toContain('6 numbers in its rules can be tuned.');
    expect(words(part('honest'))).toContain('The data goes up to 2025-12-31.');
    for (const line of honestLines(flowSummary()))
      expect(GLOSSARY[line.help as keyof typeof GLOSSARY].short).toBeTruthy();
    expect(part('honest').querySelectorAll('app-help-tip button.trigger')).toHaveLength(3);
  });

  it('shows the newest trades first and folds the rest', async () => {
    const { part } = await render(flowSummary());
    const lists = [...part('trades').querySelectorAll('ul')];
    expect(lists[0].children).toHaveLength(5);
    expect(words(lists[0].children[0])).toContain('Bought T0.US, still held');
    expect(words(part('trades'))).toContain('More trades (2)');
    expect(words(part('trades'))).toContain('Only the newest are shown (7).');
  });

  it('says the three figures in Greek as money made, not as made on a day', async () => {
    activeLanguage.set('el');
    try {
      const { part } = await render(flowSummary());
      const tiles = [...part('figures').querySelectorAll('app-stat-tile')];
      expect(tiles.map((n) => words(n.querySelector('.label')))).toEqual([
        'Απόδοση',
        'Μεγαλύτερη πτώση',
        'Κλεισμένες συναλλαγές',
      ]);
    } finally {
      activeLanguage.set('en');
    }
  });

  it('keeps a daily trade on its own day in a zone west of UTC', async () => {
    activeFormat.set({ locale: 'en-US', timeZone: 'America/New_York', dateStyle: 'iso' });
    try {
      const summary = flowSummary();
      summary.trades = [
        {
          ticker: 'AAA.US',
          bought: '2025-03-03T00:00:00Z',
          sold: '2025-03-10T00:00:00+00:00',
          return_pct: 0.02,
        },
      ];
      const { part } = await render(summary);
      expect(words(part('trades'))).toContain('2025-03-03');
      expect(words(part('trades'))).toContain('Bought AAA.US, sold 2025-03-10');
    } finally {
      activeFormat.set(browserFormat());
    }
  });

  it('offers one next step with its reason, and a button only when the page can do it (REQ-FLOW-TEST-9)', async () => {
    const { el, part, fixture } = await render(flowSummary());
    expect(el.querySelectorAll('.next')).toHaveLength(1);
    expect(words(part('next'))).toBe(
      'Change one thing and test again. With one change at a time you see what helped.',
    );
    const asked: string[] = [];
    fixture.componentInstance.act.subscribe((code) => asked.push(code));
    fixture.componentRef.setInput('actions', ['change_one']);
    fixture.detectChanges();
    (part('next').querySelector('button') as HTMLButtonElement).click();
    expect(asked).toEqual(['change_one']);
  });

  it('knows a sentence, a reason and a button for every code', () => {
    for (const code of Object.keys(NEXT_TEXTS) as FlowNext['code'][]) {
      expect(NEXT_TEXTS[code].reason).toBeTruthy();
      expect(NEXT_BUTTONS[code]).toBeTruthy();
    }
    // A code this console does not know yet: the API's own English.
    const later = { code: 'later' as FlowVerdict['code'], params: {}, message: 'Said by the API.' };
    expect(verdictText(later)).toBe('Said by the API.');
  });
});

describe('results of a rule strategy', () => {
  beforeEach(() =>
    TestBed.configureTestingModule({ providers: [provideFakeChart(), provideRouter([])] }),
  );

  it('a backtest leads with the verdict and gives no win rate on few trades', () => {
    const fixture = TestBed.createComponent(BacktestResultView);
    fixture.componentRef.setInput('result', {
      ...BACKTEST_RESULT_FULL,
      trade_stats: { ...BACKTEST_RESULT_FULL.trade_stats!, win_rate: null },
      summary: tooFewSummary(),
    });
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelectorAll('app-flow-result')).toHaveLength(1);
    expect(el.querySelector('#bt-risk-title')).toBeNull();
    const rate = [...el.querySelectorAll('app-figure-grid dl > div')].find(
      (d) => words(d.querySelector('dt')) === 'Win rate',
    )!;
    expect(words(rate.querySelector('dd'))).toBe(TOO_FEW);
  });

  it('says when a forecasting model may know the years of a test (REQ-FLOW-BLOCK-10)', () => {
    const fixture = TestBed.createComponent(BacktestResultView);
    fixture.componentRef.setInput('result', BACKTEST_RESULT_FULL);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.known-years')).toBeNull();
    fixture.componentRef.setInput('result', {
      ...BACKTEST_RESULT_FULL,
      known_years: { model: 'chronos_2', until: '2025-10-30' },
    });
    fixture.detectChanges();
    expect(words(el.querySelector('.known-years'))).toContain(
      'This model may already know these years.',
    );
    expect(words(el.querySelector('.known-years'))).toContain('2025-10-30');
  });

  it('a lab run keeps its robustness verdict and has one next step', () => {
    const fixture = TestBed.createComponent(LabRunResultView);
    fixture.componentRef.setInput('result', { ...LAB_RUN_VIEW_FULL, summary: flowSummary() });
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelectorAll('[data-part="verdict"]')).toHaveLength(1);
    expect(el.querySelectorAll('#lab-verdict')).toHaveLength(1);
    expect(el.querySelectorAll('.next')).toHaveLength(1);
    expect(el.querySelector('[data-part="more"] .tests')).not.toBeNull();
    expect(words(el)).toContain('Best score on past data');
  });

  it('a lab run on too few trades shows no score and no test figure', () => {
    const fixture = TestBed.createComponent(LabRunResultView);
    fixture.componentRef.setInput('result', { ...LAB_RUN_VIEW_FULL, summary: tooFewSummary() });
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(words(el)).not.toContain('Best score on past data');
    expect(el.querySelector('#lr-bench-title')).toBeNull();
    const reasons = [...el.querySelectorAll('.tests .reason')].map(words);
    expect(new Set(reasons)).toEqual(new Set([TOO_FEW]));
    expect(el.querySelector('.tests dl')).toBeNull();
  });
});
