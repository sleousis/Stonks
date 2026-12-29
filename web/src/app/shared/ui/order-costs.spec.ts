import { activeFormat, browserFormat } from '../../core/format/format';
import { costsLine, totalCosts, totalTaxes } from './order-costs';

const est = (total: number) => ({
  spread_and_impact: total / 2,
  fees: total / 2,
  total,
  model: 'cost_model' as const,
});

describe('order costs (REQ-UX-MONEY-8)', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-US', timeZone: 'UTC', dateStyle: 'iso' }));
  afterEach(() => activeFormat.set(browserFormat()));

  it('sums the estimates it has', () => {
    expect(totalCosts([est(1), null, est(2.5)])).toBe(3.5);
    expect(totalCosts([null, undefined])).toBeNull();
    expect(totalCosts([])).toBeNull();
  });

  it('reads as an estimate, and never as free when unknown', () => {
    expect(costsLine(1.234, 'USD')).toEqual({ label: 'Costs and fees', value: 'about $1.23' });
    expect(costsLine(null, 'USD')).toEqual({ label: 'Costs and fees', value: 'Not known' });
    expect(costsLine(6.2, 'GBP', 5).value).toBe('about £6.20, of which £5.00 is tax');
    expect(totalTaxes([{ ...est(6), taxes: 5 }, est(1), null])).toBe(5);
  });
});
