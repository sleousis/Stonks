import { TestBed } from '@angular/core/testing';

import type { BacktestResult, FillSourcesView, TimingView } from '../../api/models';
import { BACKTEST_RESULT_FULL } from '../../../testing/lab-fixtures';
import { FillSources, compareRows, fillShareText } from './fill-sources';
import { TimeSplitLine, partSeconds } from './time-split-line';

const TIMING: TimingView = {
  reading: 1.2,
  scoring: 7.1,
  orders: 0.2,
  filling: 0.04,
  reporting: 0.001,
  other: 0,
  total: 8.541,
  slowest: 'scoring',
};

function line(timing: TimingView | null): string {
  const fixture = TestBed.createComponent(TimeSplitLine);
  fixture.componentRef.setInput('timing', timing);
  fixture.detectChanges();
  return (fixture.nativeElement as HTMLElement).textContent!.trim();
}

describe('TimeSplitLine (REQ-LEAD-SPEED-6)', () => {
  it('names the slowest part first, then the others by length', () => {
    expect(line(TIMING)).toBe(
      'Most time went to scoring: 7.1 s of 8.5 s of work. ' +
        'Then reading data 1.2 s, building orders 0.2 s, filling orders 0.04 s.',
    );
  });

  it('shows nothing for a result without times', () => {
    expect(line(null)).toBe('');
    expect(line({ ...TIMING, reading: 0, scoring: 0, orders: 0, filling: 0 })).toBe('');
  });

  it('writes long parts in minutes', () => {
    expect(partSeconds(150)).toBe('2.5 min');
    expect(partSeconds(90)).toBe('90 s');
  });
});

const SOURCES: FillSourcesView = {
  trades: 60,
  quotes: 25,
  bars: 15,
  trades_share: 0.6,
  quotes_share: 0.25,
  bars_share: 0.15,
  bar_only: {
    final_return: 0.05,
    sharpe: 1.5,
    max_drawdown: -0.04,
    trade_count: 50,
    costs_paid: 20,
  },
};

describe('FillSources (REQ-LEAD-TICK-4)', () => {
  const result: BacktestResult = { ...BACKTEST_RESULT_FULL, final_return: 0.042, sharpe: 1.35 };

  it('states the share of fills from trades, quotes and bars', () => {
    expect(fillShareText(SOURCES)).toBe(
      'Real trades set the price of 60% of the fills, real quotes 25% and the bars 15%.',
    );
    expect(fillShareText({ ...SOURCES, trades: 0, quotes: 0 })).toContain(
      'every fill used the bars',
    );
    expect(fillShareText({ ...SOURCES, trades: 0, quotes: 0, bars: 0 })).toContain(
      'Nothing filled',
    );
  });

  it('puts the result next to the bar-only one', () => {
    const [total, sharpe] = compareRows(result, SOURCES);
    expect([total.mine, total.bars, total.change]).toEqual(['+4.20%', '+5.00%', '-0.80%']);
    expect([sharpe.mine, sharpe.bars, sharpe.change]).toEqual(['1.35', '1.5', '-0.15']);
  });

  it('shows no comparison when every fill used the bars', () => {
    const fixture = TestBed.createComponent(FillSources);
    fixture.componentRef.setInput('result', result);
    fixture.componentRef.setInput('sources', SOURCES);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelectorAll('tbody tr')).toHaveLength(5);
    fixture.componentRef.setInput('sources', { ...SOURCES, trades: 0, quotes: 0 });
    fixture.detectChanges();
    expect(el.querySelector('table')).toBeNull();
  });
});
