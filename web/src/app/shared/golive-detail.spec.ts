import { activeLanguage } from '../core/i18n/language';
import { loadGreek } from '../core/i18n/translate';
import { DETAIL_WORDS, goliveDetail } from './golive-detail';

/** Lines as `src/stonks/production/golive.py` writes them, one of each kind. */
const LINES = [
  'Paper trading, measured on its paper trading results',
  "Live, measured on the main portfolio's results",
  'Stopped, so it has no paper trading record',
  '1 day of paper trading, needs at least 63',
  '4 days of paper trading, needs at least 252: the longer of 63 days and a 900 day minimum track record from the out-of-sample Sharpe 0.40 (at most 252 days)',
  '4 days of paper trading, needs at least 252: the longer of 63 days and an endless minimum track record from the out-of-sample test (at most 252 days)',
  '4 days of paper trading, cannot work out the minimum track record: no out-of-sample test on record',
  'No paper trading results yet',
  "No paper trading results yet (1.5x the backtest's worst fall 10.00% = 15.00%)",
  'Deepest fall 3.20%, limit 15.00%',
  'Paper return +1.20% vs backtest -0.40% (gap +1.60%, limit ±5.00%)',
  'The out-of-sample backtest has no expected return to compare with',
  'Paper return unknown: paper trading started from zero',
  '1 paper trade filled, needs at least 20',
  'No robustness tests on record',
  '3 of 5 robustness tests passed, failed: Past crises, Noisy prices',
  '3 of 5 robustness tests passed (not required)',
  '5 of 5 robustness tests passed',
  'No Monte Carlo test on record, so there is no band to compare with',
  'Paper drawdown 3.00% vs Monte Carlo worst case 12.00%, paper return +1.00% vs Monte Carlo floor -4.00%',
  'Paper drawdown 3.00% vs Monte Carlo worst case 12.00%, no Monte Carlo return floor on record (drawdown only)',
  'Paper drawdown 3.00% vs Monte Carlo worst case 12.00%, paper return unknown so it cannot meet the Monte Carlo floor',
  'No backtest drawdown on record from the out-of-sample test',
  "Within the quit rule: paper drawdown 3.00% vs limit 12.00% (1.5x the backtest's worst fall 8.00% = 12.00%)",
  "Quit rule tripped, stop paper trading: paper drawdown 13.00% vs limit 12.00% (1.5x the backtest's worst fall 8.00% = 12.00%)",
  '1 of 3 tests of the full test suite on record, missing: Past crises, Room to grow',
  '3 of 3 tests of the full test suite on record',
  'No crisis test on record, so it is not known whether the backtest went through a market crisis',
  'Not seen through a market crisis: the price history does not reach any of the crisis periods, so this cannot be checked yet',
  'Seen through 2 market crisis periods in its backtest: the 2020 COVID crash and the 2022 rate shock',
  'No trading costs on record for the backtest',
  'The backtest paid a fee, the spread and market impact',
  'The backtest ran with zero costs',
  'No hypothesis written down',
  'Hypothesis of 12 characters, needs at least 40',
  '8 backtest trades in the out-of-sample test, needs at least 30',
  'No backtest trade count on record',
  'No cost stress test on record',
  'Tested without borrow costs: the test data had no short trades',
  'Borrow fee 0.50% a year, Sharpe 0.80 at triple the fee',
  'Borrow fee 0.10% a year is below 0.30%',
  'Borrow fee 0.10% a year is below 0.30%, sharpe -0.20 at triple the borrow fee is not above zero',
  'Sharpe -0.20 at triple the borrow fee is not above zero',
];

/** Names that stay as they are in Greek text. */
const NAMES = /Monte Carlo|Sharpe|COVID|spread/g;

describe('the line under an approval check (U-21)', () => {
  beforeAll(() => loadGreek());
  afterEach(() => activeLanguage.set('en'));

  it.each(LINES)('has no English word left in Greek: %s', (line) => {
    activeLanguage.set('el');
    expect(goliveDetail(line).replace(NAMES, '')).not.toMatch(/[A-Za-z]{2,}/);
  });

  it('keeps every figure it names', () => {
    activeLanguage.set('el');
    const said = goliveDetail('Paper return +1.20% vs backtest -0.40% (gap +1.60%, limit ±5.00%)');
    for (const figure of ['+1.20%', '-0.40%', '+1.60%', '±5.00%']) expect(said).toContain(figure);
  });

  it('has Greek for every cost and crisis the server names', () => {
    activeLanguage.set('el');
    for (const word of DETAIL_WORDS) {
      expect(goliveDetail(`The backtest paid ${word}`)).not.toContain(word);
    }
  });

  it('shows a line it does not know as the server wrote it', () => {
    activeLanguage.set('el');
    expect(goliveDetail('A new kind of check, 3 of 4')).toBe('A new kind of check, 3 of 4');
  });

  it("keeps the server's own line in English, in the words people read", () => {
    expect(goliveDetail('4 days of paper trading, needs at least 252')).toBe(
      '4 days on trial, needs at least 252',
    );
  });
});
