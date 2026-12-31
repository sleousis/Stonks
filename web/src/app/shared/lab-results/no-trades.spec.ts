import type { NoTradesView } from '../../api/models';
import { noTradesText } from './no-trades';

describe('noTradesText', () => {
  const view = (strategy: string): NoTradesView =>
    ({
      code: 'no_signals',
      params: { strategy, days: 420, names: 3 },
      message: 'API English',
    }) as unknown as NoTradesView;

  it('names the strategy in words, never by its id', () => {
    expect(noTradesText(view('rule_based'))).toBe(
      'Rule based gave no buy signal on any of the 420 days for the 3 stocks it was asked about.',
    );
    expect(noTradesText(view('momentum_3fa9c21b'))).toContain('Momentum 3fa9 gave');
  });
});
