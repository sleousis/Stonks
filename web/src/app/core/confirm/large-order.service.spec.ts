import { activeFormat, browserFormat } from '../format/format';
import { activeLanguage } from '../i18n/language';
import { loadGreek } from '../i18n/translate';
import { largeReasonText } from './large-order.service';

/** One of each sentence `production/fat_finger.py` writes. */
const REASONS = [
  'it is 25% of the portfolio, above 10% of its value',
  'it is 12.5 times your usual order, above 5 times your median of 1,250.50',
  'it is 1,600 shares, above the 500 share confirmation level',
  'it is 1,600 shares, 8.0 times your usual 200',
];

describe('why an order is large (REQ-PORT-PRE-14)', () => {
  beforeAll(() => loadGreek());
  afterEach(() => {
    activeLanguage.set('en');
    activeFormat.set(browserFormat());
  });

  it('keeps the words of the server in English', () => {
    for (const reason of REASONS) {
      expect(largeReasonText([reason])).toBe(`I${reason.slice(1)}.`);
    }
    expect(largeReasonText(REASONS.slice(0, 2))).toBe(
      `I${REASONS[0].slice(1)}, and ${REASONS[1]}.`,
    );
    expect(largeReasonText([])).toBe('It is much larger than usual.');
  });

  it('says every reason in Greek with its figures', () => {
    activeLanguage.set('el');
    for (const reason of REASONS) {
      const text = largeReasonText([reason]);
      expect(text).not.toMatch(/[a-z]/i);
      for (const figure of reason.match(/\d[\d.,]*%?(?=\s|$)/g) ?? []) {
        expect(text).toContain(figure);
      }
    }
    expect(largeReasonText(REASONS.slice(0, 2))).not.toMatch(/[a-z]/i);
  });

  it('shows a reason it does not know as it came', () => {
    expect(largeReasonText(['it is new'])).toBe('It is new.');
  });
});
