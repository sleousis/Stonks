import {
  MISSING,
  activeFormat,
  browserFormat,
  currencyDigits,
  formatMoney,
  formatMoneyApart,
  formatPercent,
  formatPrice,
  formatQuantity,
  roundPrice,
} from './format';

describe('how figures are shown (docs/design/figures.md)', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-US', timeZone: 'UTC', dateStyle: 'iso' }));
  afterEach(() => activeFormat.set(browserFormat()));

  it("rounds money to the currency's minor unit (REQ-UX-DATA-2)", () => {
    expect(formatMoney(1234.567, { currency: 'USD' })).toBe('$1,234.57');
    expect(formatMoney(1234.567, { currency: 'JPY' })).toBe('¥1,235');
    expect(formatMoney(1.2345, { currency: 'KWD' })).toMatch(/^KWD\s1\.235$/);
    expect([currencyDigits('EUR'), currencyDigits('JPY'), currencyDigits('KWD')]).toEqual([
      2, 0, 3,
    ]);
  });

  it('rounds a price to type so that it still meets the exact close (REQ-EXEC-MAN-21)', () => {
    expect(roundPrice(39.954, 'USD', 'up')).toBe(39.96);
    expect(roundPrice(39.949, 'USD', 'up')).toBe(39.95);
    expect(roundPrice(39.956, 'USD', 'down')).toBe(39.95);
    expect(roundPrice(25.1, 'USD', 'up')).toBe(25.1);
    expect(roundPrice(1234.2, 'JPY', 'up')).toBe(1235);
    expect(roundPrice(0.0123456, 'USD', 'up')).toBeGreaterThanOrEqual(0.0123456);
  });

  it('never guesses a currency (REQ-UX-MONEY-10)', () => {
    for (const currency of [null, undefined, '', 'dollars'])
      expect(formatMoney(12.5, { currency })).toBe('12.50');
  });

  it('keeps pence apart from pounds', () => {
    expect(formatPrice(250, 'GBp')).toMatch(/^GBX\s250\.00$/);
    expect(formatPrice(250, 'GBX')).toMatch(/^GBX\s250\.00$/);
    expect(formatPrice(2.5, 'GBP')).toBe('£2.50');
  });

  it('keeps the figures of a small price, and of no amount', () => {
    expect(formatPrice(0.00001234, 'USD')).toBe('$0.00001234');
    expect(formatPrice(0.5, 'USD')).toBe('$0.50');
    expect(formatPrice(97.5, 'USD')).toBe('$97.50');
    expect(formatPrice(0, 'USD')).toBe('$0.00');
    expect(formatMoney(0.001234, { currency: 'USD' })).toBe('$0.00');
  });

  it('shows amounts in different currencies apart, never added up', () => {
    const amounts = [
      { amount: 100.004, currency: 'USD' },
      { amount: 40, currency: 'EUR' },
      { amount: 20.004, currency: 'USD' },
    ];
    expect(formatMoneyApart(amounts)).toBe('$120.01 + €40.00');
    expect(formatMoneyApart([])).toBe(MISSING);
  });

  it('shows percents to 2 places', () => {
    expect(formatPercent(0.012345)).toBe('1.23%');
  });

  it('shows a quantity as it was sized, never as zero or another size', () => {
    expect(formatQuantity(1200)).toBe('1,200');
    expect(formatQuantity(2.7512)).toBe('2.7512');
    expect(formatQuantity(0.00012345)).toBe('0.00012345');
    expect(formatQuantity(null)).toBe(MISSING);
  });
});
