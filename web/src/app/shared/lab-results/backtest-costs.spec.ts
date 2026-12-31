import { TestBed } from '@angular/core/testing';

import type { BacktestCostsView } from '../../api/models';
import { BACKTEST_RESULT, BACKTEST_RESULT_FULL } from '../../../testing/lab-fixtures';
import { FakeChartEngine, provideFakeChart } from '../../../testing/fake-chart';
import { BacktestCosts, costFigures, costRulesText, taxNotes } from './backtest-costs';
import { BacktestResultView, convertedText } from './backtest-result';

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

  it('names what changing currency took, only when a trade paid it', () => {
    const labels = (c: BacktestCostsView) => costFigures(c, 'EUR').map((f) => f.label);
    expect(labels({ ...PAID, conversion: 0 })).not.toContain('Currency conversion');
    expect(costFigures({ ...PAID, conversion: 5.6 }, 'EUR').at(-1)).toMatchObject({
      label: 'Currency conversion',
      value: '€5.60',
    });
  });

  it('says which shares were converted into the test currency', () => {
    expect(convertedText({ converted_from: ['GBP', 'USD'], currency: 'EUR' })).toBe(
      'Money is in EUR. Shares in GBP, USD were converted at the rate known each day.',
    );
    expect(convertedText({ converted_from: [], currency: 'EUR' })).toBe('');
    expect(convertedText({ currency: 'GBX' })).toBe('');
  });

  it('shows money and its share of the starting cash', () => {
    const [total, fees, spread] = costFigures(PAID, 'USD');
    expect(total).toMatchObject({ value: '$12.40', unit: '0.12% of the starting cash' });
    expect(fees.value).toBe('$10.00');
    expect(spread.value).toBe('$2.40');
  });

  it('puts the market taxes on their own line, with the official rate (REQ-LAB-DATA-22)', () => {
    const source = 'https://www.legislation.gov.uk/ukpga/1996/8/section/194';
    const costs: BacktestCostsView = {
      ...PAID,
      total: 17.4,
      taxes: [
        {
          name: 'uk_stamp_duty',
          label: 'UK stamp duty',
          country: 'GB',
          amount: 4,
          currency: 'USD',
          rates: [{ since: '1996-07-01', bps: 50, source }],
        },
        {
          name: 'new_tax',
          label: 'A new tax',
          country: 'XX',
          amount: 1,
          currency: 'USD',
          rates: [],
        },
      ],
      tax_gaps: [{ ticker: 'X.LSE', reason: 'company_unknown' }],
    };
    expect(costFigures(costs, 'USD').map((f) => [f.label, f.value])).toEqual([
      ['Total cost', '$17.40'],
      ['Fees', '$10.00'],
      ['Market taxes', '$5.00'],
      ['Spread and price impact', '$2.40'],
    ]);
    const fixture = TestBed.createComponent(BacktestCosts);
    fixture.componentRef.setInput('costs', costs);
    fixture.componentRef.setInput('currency', 'USD');
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const rows = [...el.querySelectorAll('li')].map((li) => li.textContent?.trim());
    expect(rows[0]).toContain('UK stamp duty');
    expect(rows[0]).toContain('$4.00');
    expect(rows[0]).toContain('0.50% since');
    expect(rows[1]).toContain('A new tax');
    expect(el.querySelector('li a')?.getAttribute('href')).toBe(source);
    expect(el.textContent).toContain('no market tax was charged: X.LSE.');
  });

  it('lists two rates that come from one official page', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    const source = 'https://www.agenziaentrate.gov.it/decree.pdf';
    const fixture = TestBed.createComponent(BacktestCosts);
    fixture.componentRef.setInput('costs', {
      ...PAID,
      taxes: [
        {
          name: 'italy_transaction_tax',
          label: 'Italian transaction tax',
          country: 'IT',
          amount: 4,
          currency: 'EUR',
          rates: [
            { since: '2013-03-01', bps: 12, source },
            { since: '2014-01-01', bps: 10, source },
          ],
        },
      ],
    } satisfies BacktestCostsView);
    fixture.detectChanges();
    expect((fixture.nativeElement as HTMLElement).querySelectorAll('li a')).toHaveLength(2);
    expect(warn).not.toHaveBeenCalled();
    warn.mockRestore();
  });

  it('says what the data lacked, once per reason', () => {
    const gaps = ['A', 'B', 'C', 'D', 'E', 'F', 'G'].map((t) => ({
      ticker: `${t}.PA`,
      reason: 'size_unknown' as const,
    }));
    expect(taxNotes(PAID)).toEqual([]);
    const [note, ...rest] = taxNotes({ ...PAID, tax_gaps: gaps });
    expect(note).toContain('A.PA, B.PA, C.PA, D.PA, E.PA and 2 more.');
    expect(rest).toEqual([]);
  });

  it('shows no tax line when no market took one', () => {
    expect(costFigures({ ...PAID, taxes: [] }, 'USD')).toHaveLength(3);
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
