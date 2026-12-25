import { activeLanguage } from '../../core/i18n/language';
import { loadGreek } from '../../core/i18n/translate';
import { reasonText } from './plan-text';

/** What the server stores (stonks.plans.sizing and stonks.plans.runner). */
const STORED = [
  "there is no price for it in the plan's currency",
  'one share costs more than the money for it',
  'the portfolio is archived',
  'the portfolio is paused',
  'the plan ended',
  'the plan stopped buying it, and its money is kept',
  'the money was not at your broker within 5 trading days, so nothing was bought',
  'it was taken off its exchange',
  'it merged into another company on 2026-04-14',
  'it has had no price since 2026-04-14',
  'Stonks was off for 8 trading days after the date, more than 5, so nothing was bought',
  'the date could not be worked for 6 trading days, more than 5, so nothing was bought',
  'the money went in for strat_1 to invest at its next run',
  'carried to the next date. AAA.XETRA: one share costs more than the money for it; BBB.XETRA: the order was refused',
  'the portfolio is paused',
];

describe('reasonText', () => {
  afterEach(() => activeLanguage.set('en'));

  it('keeps the stored sentence in English', () => {
    for (const reason of STORED) expect(reasonText(reason)).toBe(reason);
  });

  it('reads every stored sentence in Greek', async () => {
    await loadGreek();
    activeLanguage.set('el');
    for (const reason of STORED) {
      const text = reasonText(reason);
      expect(text, reason).toMatch(/[α-ω]/);
      expect(text, reason).not.toMatch(/share|bought|carried|refused|invest/);
    }
    expect(reasonText(STORED.find((r) => r.startsWith('Stonks was off'))!)).toContain('8 ημέρες');
    expect(reasonText(STORED.find((r) => r.startsWith('carried'))!)).toContain(
      'AAA.XETRA: μία μετοχή',
    );
  });

  it('shows a sentence it does not know as it came', () => {
    expect(reasonText('the broker said no')).toBe('the broker said no');
  });
});
