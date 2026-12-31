import { provideRouter } from '@angular/router';
import { TestBed } from '@angular/core/testing';

import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import {
  CompareResults,
  type CompareSide,
  compareSeries,
  sharpeWithTries,
} from './compare-results';

const line = (...values: number[]) =>
  values.map((value, i) => ({ timestamp: `2026-01-0${i + 1}T00:00:00Z`, value }));

const A: CompareSide = {
  name: 'Backtest 1',
  interval: '1d',
  equity: line(10_000, 11_000),
  benchmark: { name: 'SPY', equity: line(400, 440) },
};
const B: CompareSide = { ...A, name: 'Backtest 2', equity: line(20_000, 19_000) };

describe('sharpeWithTries', () => {
  it('never shows a Sharpe ratio without its try count', () => {
    expect(sharpeWithTries(1.2, 12)).toBe('1.2 (12 tries)');
    expect(sharpeWithTries(1.2, 1)).toBe('1.2 (1 try)');
    expect(sharpeWithTries(1.2, null)).toBe('1.2 (tries not known)');
    expect(sharpeWithTries(null, 12)).toBe('–');
  });
});

describe('compareSeries', () => {
  it('rebases every line to 100 and draws a shared benchmark once', () => {
    const series = compareSeries(A, B);
    expect(series.map((s) => s.id)).toEqual(['a', 'b', 'bench-a']);
    expect(series.map((s) => s.points[0].value)).toEqual([100, 100, 100]);
    expect(series[0].points[1].value).toBeCloseTo(110);
    expect(series[1].points[1].value).toBeCloseTo(95);
  });

  it('names both benchmarks when they differ', () => {
    const other = { ...B, benchmark: { name: 'QQQ', equity: line(300, 330) } };
    const labels = compareSeries(A, other).map((s) => s.label);
    expect(labels).toEqual(['A: Backtest 1', 'B: Backtest 2', 'SPY (A)', 'QQQ (B)']);
  });

  it('draws nothing for a side without a curve', () => {
    expect(compareSeries({ ...A, equity: [], benchmark: null }, B).map((s) => s.id)).toEqual([
      'b',
      'bench-b',
    ]);
  });
});

describe('CompareResults', () => {
  it('marks the settings that differ, not the figures', () => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), provideFakeChart(new FakeChartEngine())],
    });
    const fixture = TestBed.createComponent(CompareResults);
    fixture.componentRef.setInput('a', A);
    fixture.componentRef.setInput('b', B);
    fixture.componentRef.setInput('note', 'Other dates.');
    fixture.componentRef.setInput('groups', [
      { title: 'Results', rows: [{ label: 'Worst drop', a: '-1%', b: '-2%' }] },
      {
        title: 'Rules',
        marks: true,
        rows: [
          { label: 'Buy when', a: 'x', b: 'y' },
          { label: 'Stops', a: 'same', b: 'same' },
        ],
      },
    ]);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const differs = [...el.querySelectorAll('tr.differs th')].map((t) => t.textContent);
    expect(differs).toHaveLength(1);
    expect(differs[0]).toContain('Buy when');
    expect(differs[0]).toContain('Different');
    expect(el.querySelector('.note')!.textContent).toContain('Other dates.');
    expect(el.querySelector('app-research-only')).not.toBeNull();
  });
});
