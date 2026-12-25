import { sessionLabel } from './day-change';
import {
  activeFormat,
  browserFormat,
  MISSING,
  formatCountry,
  formatDate,
  formatLongDay,
  formatNumber,
  formatWeekday,
  uiLanguage,
  wordsLocale,
} from './format';
import { agendaDayLabel } from '../../pages/calendar/calendar-view';
import { monthName } from '../../pages/journal/journal-format';
import { sessionDayName } from '../../pages/home/home.page';

// 2026-12-06: a Chrome profile whose first language is Greek showed "Δευ"
// for Monday in an English console. Words follow the console's language;
// numbers keep following the reader's format locale.
describe('date words follow the console language', () => {
  afterEach(() => {
    activeFormat.set(browserFormat());
    uiLanguage.set('en');
  });

  it('names weekdays in English when the browser language is Greek', () => {
    activeFormat.set({ locale: 'el', timeZone: 'UTC', dateStyle: 'iso' });
    expect(formatWeekday('2026-12-07T14:30:00Z')).toBe('Mon');
    expect(formatLongDay('2026-12-07T14:30:00Z')).toContain('Monday');
  });

  it('keeps Greek number formatting for a Greek format locale', () => {
    activeFormat.set({ locale: 'el-GR', timeZone: 'Europe/Berlin', dateStyle: 'locale' });
    expect(formatWeekday('2026-12-07T14:30:00Z')).toBe('Mon');
    expect(formatNumber(1234.56)).toBe('1.234,56');
    expect(formatDate('2026-12-07')).toContain('Dec');
  });

  it('keeps the region of an English format locale', () => {
    activeFormat.set({ locale: 'en-GB', timeZone: 'UTC', dateStyle: 'iso' });
    expect(wordsLocale()).toBe('en-GB');
    activeFormat.set({ locale: 'el', timeZone: 'UTC', dateStyle: 'iso' });
    expect(wordsLocale()).toBe('en');
  });

  it('every page helper that spells a day or month says it in English', () => {
    activeFormat.set({ locale: 'el', timeZone: 'UTC', dateStyle: 'iso' });
    const now = new Date('2026-12-10T12:00:00Z');
    expect(sessionLabel('2026-12-07', now)).toBe('Monday');
    expect(sessionDayName('2026-12-07', now)).toContain('Monday');
    expect(agendaDayLabel('2026-12-07')).toContain('Mon');
    expect(monthName('2026-03')).toContain('March');
  });

  it('switches the words once the console speaks Greek', () => {
    activeFormat.set({ locale: 'el-GR', timeZone: 'UTC', dateStyle: 'iso' });
    uiLanguage.set('el');
    expect(formatWeekday('2026-12-07T14:30:00Z')).toBe('Δευ');
  });
});

// REQ-ACCT-REG-14: the sign-ups list names the country of the sign-up IP.
describe('formatCountry', () => {
  afterEach(() => uiLanguage.set('en'));

  it('names a country in the console language', () => {
    expect(formatCountry('GR')).toBe('Greece');
    uiLanguage.set('el');
    expect(formatCountry('GR')).toBe('Ελλάδα');
  });

  it('shows a dash for no code and the code when it cannot be named', () => {
    expect(formatCountry(null)).toBe(MISSING);
    expect(formatCountry('not a code')).toBe('not a code');
  });
});
