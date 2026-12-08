import {
  MISSING,
  activeFormat,
  browserFormat,
  exchangeTime,
  formatTime,
  formatWeekday,
} from './format';

describe('formatTime and formatWeekday', () => {
  afterEach(() => activeFormat.set(browserFormat()));

  it('shows a 24-hour clock time in the preferred zone', () => {
    activeFormat.set({ locale: 'en-US', timeZone: 'America/New_York', dateStyle: 'iso' });
    expect(formatTime('2026-09-26T13:30:00Z')).toBe('09:30');
    expect(formatTime('2026-09-26T20:05:00Z')).toBe('16:05');
    activeFormat.set({ locale: 'en-US', timeZone: 'Asia/Tokyo', dateStyle: 'iso' });
    expect(formatTime('2026-09-26T20:05:00Z')).toBe('05:05');
  });

  it('names the weekday in the locale', () => {
    activeFormat.set({ locale: 'en-US', timeZone: 'UTC', dateStyle: 'iso' });
    expect(formatWeekday('2026-09-28T13:30:00Z')).toBe('Mon');
  });

  it('copes with missing or bad input', () => {
    expect(formatTime(null)).toBe(MISSING);
    expect(formatTime('soon')).toBe('soon');
    expect(formatWeekday(undefined)).toBe(MISSING);
  });
});

describe('exchangeTime (REQ-UX-DS-7)', () => {
  afterEach(() => activeFormat.set(browserFormat()));

  it('gives the same moment in the exchange zone, with the city', () => {
    activeFormat.set({ locale: 'en-GB', timeZone: 'Europe/Berlin', dateStyle: 'iso' });
    expect(formatTime('2026-09-28T13:30:00Z')).toBe('15:30');
    expect(exchangeTime('2026-09-28T13:30:00Z', 'America/New_York')).toBe(
      'Exchange time: 09:30 New York',
    );
  });

  it('names the weekday when the exchange is on another day', () => {
    activeFormat.set({ locale: 'en-GB', timeZone: 'Asia/Tokyo', dateStyle: 'iso' });
    // 11:00 Monday in Tokyo is 22:00 Sunday in New York.
    expect(exchangeTime('2026-09-28T02:00:00Z', 'America/New_York')).toBe(
      'Exchange time: Sun 22:00 New York',
    );
  });

  it('says nothing without a zone or a time', () => {
    expect(exchangeTime('2026-09-28T13:30:00Z', null)).toBeNull();
    expect(exchangeTime(null, 'America/New_York')).toBeNull();
    expect(exchangeTime('2026-09-28T13:30:00Z', 'Not/AZone')).toBeNull();
  });
});
