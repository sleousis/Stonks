import {
  MISSING,
  activeFormat,
  browserFormat,
  exchangeTime,
  formatClock,
  formatPoint,
  formatTime,
  formatWeekday,
  marketTime,
  zoneName,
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

  it('shows the seconds for bars shorter than a minute', () => {
    activeFormat.set({ locale: 'en-US', timeZone: 'America/New_York', dateStyle: 'iso' });
    expect(formatClock('2026-09-26T13:30:05Z')).toBe('09:30:05');
    expect(formatClock(null)).toBe(MISSING);
    expect(formatClock('soon')).toBe('soon');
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

describe('the zone named beside a time (REQ-QUAL-I18N-3)', () => {
  afterEach(() => activeFormat.set(browserFormat()));
  const zone = (timeZone: string) =>
    activeFormat.set({ locale: 'en-GB', timeZone, dateStyle: 'iso' });

  it('names the city and the offset, which follows the clock changes', () => {
    zone('Europe/Berlin');
    expect(zoneName(new Date('2026-12-14T12:00:00Z'))).toBe('Berlin (GMT+1)');
    expect(zoneName(new Date('2026-07-14T12:00:00Z'))).toBe('Berlin (GMT+2)');
    zone('UTC');
    expect(zoneName()).toBe('UTC');
  });

  it('writes the exchange time next to the own time', () => {
    zone('Europe/Berlin');
    expect(marketTime('2026-12-14T21:00:00Z', 'America/New_York')).toBe(
      '22:00 (Exchange time: 16:00 New York)',
    );
    expect(marketTime('2026-12-14T21:00:00Z', null)).toBe('22:00');
  });

  it('keeps a date as it is and shows a moment in the zone', () => {
    for (const tz of ['Pacific/Kiritimati', 'Pacific/Pago_Pago', 'UTC']) {
      zone(tz);
      expect(formatPoint('2026-12-18')).toBe('2026-12-18');
    }
    zone('Asia/Tokyo');
    expect(formatPoint('2026-12-14T21:00:00Z', 'America/New_York')).toBe(
      '2026-12-15 06:00 (Exchange time: Mon 16:00 New York)',
    );
  });
});
