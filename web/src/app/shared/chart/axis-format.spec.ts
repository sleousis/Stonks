import { MONEY_MASK, activeFormat, browserFormat } from '../../core/format/format';
import { axisFormatter, axisTick, flatRange, priceAxisFormat } from './axis-format';

describe('axisFormatter', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-US', timeZone: 'UTC', dateStyle: 'iso' }));
  afterEach(() => activeFormat.set(browserFormat()));

  it('uses compact money for every label when the range reaches 100k', () => {
    const fmt = axisFormatter('money', [99_000, 101_000], 'USD');
    expect(fmt(99_000)).toBe('$99K');
    expect(fmt(100_000)).toBe('$100K');
  });

  it('uses full money with no cents for a mid range', () => {
    const fmt = axisFormatter('money', [9_000, 12_000], 'USD');
    expect(fmt(9_500)).toBe('$9,500');
    expect(fmt(10_250.4)).toBe('$10,250');
  });

  it('keeps cents for small prices', () => {
    const fmt = axisFormatter('money', [12, 14.5], 'USD');
    expect(fmt(12.5)).toBe('$12.50');
  });

  it('formats plain numbers once per axis', () => {
    const fmt = axisFormatter('number', [50_000, 250_000]);
    expect(fmt(50_000)).toBe('50K');
    expect(fmt(1.2345)).toBe('1.2');
    expect(axisFormatter('number', [0.5, 2])(1.2345)).toBe('1.23');
  });

  it('formats percent with one decimal over a wide range', () => {
    expect(axisFormatter('percent', [-0.1, 0.2])(0.123)).toBe('12.3%');
  });

  it('adds decimals for a narrow percent range so the ticks differ', () => {
    const fmt = axisFormatter('percent', [-0.0006, 0]);
    expect(fmt(-0.0002)).toBe('-0.02%');
    expect(fmt(-0.0004)).toBe('-0.04%');
  });
});

describe('flatRange', () => {
  it('gives a flat series a 1% band so the ticks differ', () => {
    expect(flatRange([10_000, 10_000, 10_000])).toEqual({ minValue: 9_900, maxValue: 10_100 });
  });

  it('gives a flat zero series a small band', () => {
    expect(flatRange([0, 0])).toEqual({ minValue: -0.01, maxValue: 0.01 });
  });

  it('leaves a series that moves to the library', () => {
    expect(flatRange([10_000, 10_400])).toBeNull();
  });

  it('leaves an empty series alone', () => {
    expect(flatRange([])).toBeNull();
  });
});

describe('priceAxisFormat (REQ-BOOKS-X-10)', () => {
  it('masks the price axis while money is hidden', () => {
    expect(priceAxisFormat(false)).toMatchObject({ type: 'price', precision: 2 });
    const hidden = priceAxisFormat(true);
    expect(hidden.formatter?.()).toBe(MONEY_MASK);
  });
});

describe('axisTick (REQ-ADV-XC-10)', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-GB', timeZone: 'Asia/Tokyo', dateStyle: 'iso' }));
  afterEach(() => activeFormat.set(browserFormat()));
  const at = '2026-12-31T20:30:00.000Z';

  it('labels an intraday tick in the zone of the person', () => {
    expect(axisTick(at, 3)).toBe('05:30');
    expect(axisTick(at, 2)).toBe('1');
    expect(axisTick(at, 1)).toBe('Jan');
    expect(axisTick(at, 0)).toBe('2027');
  });

  it('leaves a daily point to the library, so a date never moves', () => {
    expect(axisTick('2026-12-31', 2)).toBeNull();
    expect(axisTick(null, 2)).toBeNull();
  });
});
