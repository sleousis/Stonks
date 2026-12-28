import { TestBed } from '@angular/core/testing';

import type { BacktestCostsView } from '../../api/models';
import { BACKTEST_RESULT, BACKTEST_RESULT_FULL } from '../../../testing/lab-fixtures';
import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import { costFigures, costRulesText } from './backtest-costs';
import { BacktestResultView } from './backtest-result';

const PAID: BacktestCostsView = {
  source: 'configured',
  preset: null,
  schedules: [],
  total: 12.4,
  fees: 10,
  spread_and_impact: 2.4,
  share_of_start: 0.00124,
};

function rules(patch: Partial<BacktestCostsView>, currency: string | null = 'USD'): string {
  return costRulesText({ ...PAID, ...patch }, currency);
}

describe('what a backtest cost', () => {
  it('names the rules that priced the trades', () => {
    expect(rules({})).toBe('Charged with the default costs your admin set up.');
    expect(rules({ schedules: ['ibkr_fixed'] })).toBe(
      'Charged with the default costs, which use IBKR fixed fees.',
    );
    expect(rules({ source: 'preset', preset: 'realistic' })).toBe(
      'Charged with the typical costs.',
    );
    expect(rules({ source: 'preset', preset: 'ibkr_tiered', schedules: ['ibkr_tiered'] })).toBe(
      'Charged with IBKR tiered fees.',
    );
    expect(rules({ source: 'flat' })).toBe('Charged with your flat slippage and fee.');
    expect(rules({ source: 'custom' })).toBe('Charged with the costs sent with the test.');
    expect(rules({ source: 'preset', preset: 'zero' })).toContain('without trading costs');
  });

  it('never says IBKR charged a trade its schedule did not price', () => {
    expect(rules({ source: 'preset', preset: 'ibkr_tiered' })).toBe(
      'IBKR tiered fees cover shares only, so these trades paid the typical costs.',
    );
  });

  it('says the IBKR prices are for US shares when the prices are not in dollars', () => {
    const ibkr = { source: 'preset', preset: 'ibkr_fixed', schedules: ['ibkr_fixed'] } as const;
    const text = rules({ ...ibkr, schedules: [...ibkr.schedules] }, 'GBX');
    expect(text).toContain('These are the prices for US shares.');
    expect(rules({ ...ibkr, schedules: [...ibkr.schedules] }, null)).not.toContain('US shares');
    expect(rules({}, 'GBX')).not.toContain('US shares');
    expect(rules({ schedules: ['crypto_exchange'] }, 'EUR')).toBe(
      'Charged with the default costs, which use Crypto exchange fees.',
    );
  });

  it('shows money and its share of the starting cash', () => {
    const [total, fees, spread] = costFigures(PAID, 'USD');
    expect(total).toMatchObject({ value: '$12.40', unit: '0.12% of the starting cash' });
    expect(fees.value).toBe('$10.00');
    expect(spread.value).toBe('$2.40');
  });

  it('stays out of a result made before it, and of one that traded nothing', async () => {
    TestBed.configureTestingModule({ providers: [provideFakeChart(new FakeChartEngine())] });
    const fixture = TestBed.createComponent(BacktestResultView);
    fixture.componentRef.setInput('result', BACKTEST_RESULT);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('app-backtest-costs')).toBeNull();

    fixture.componentRef.setInput('result', {
      ...BACKTEST_RESULT_FULL,
      no_trades: { code: 'no_signals', message: 'It gave no signal.', params: {} },
    });
    fixture.detectChanges();
    expect(el.querySelector('app-backtest-costs')).toBeNull();
  });
});
