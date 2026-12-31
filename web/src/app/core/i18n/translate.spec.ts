import {
  activeFormat,
  browserFormat,
  formatLongDay,
  formatWeekday,
  wordsLocale,
} from '../format/format';
import { sessionLabel, sessionPhrase } from '../format/day-change';
import EL from './el.json';
import { LANGUAGES, activeLanguage, browserLanguage } from './language';
import languages from './languages.json';
import { addCatalogue, loadLanguage, msg, t } from './translate';

describe('console language (REQ-QUAL-I18N-9)', () => {
  afterEach(() => {
    activeLanguage.set('en');
    activeFormat.set(browserFormat());
  });

  it('keeps English text in English and swaps it for Greek in Greek', () => {
    expect(t('Today')).toBe('Today');
    activeLanguage.set('el');
    expect(t('Today')).toBe('Σήμερα');
  });

  it('falls back to the English text for a sentence with no Greek yet', () => {
    activeLanguage.set('el');
    expect(t('A sentence nobody translated')).toBe('A sentence nobody translated');
  });

  it('has one Greek word for a broker (docs/design/vocabulary.md)', () => {
    const wrong = Object.entries(EL).filter(([, greek]) => /μεσίτ/i.test(greek));
    expect(wrong.map(([english]) => english)).toEqual([]);
  });

  it('fills named values after translating', () => {
    expect(t('{count} approved', { count: 4 })).toBe('4 approved');
    activeLanguage.set('el');
    expect(t('{count} approved', { count: 4 })).toBe('4 εγκεκριμένες');
  });

  it('writes one full stop when a value already ends with one, such as a short unit in Greek', () => {
    expect(t('Changed {when}.', { when: 'πριν από 1 λ.' })).toBe('Changed πριν από 1 λ.');
    expect(t('Changed {when}.', { when: 'just now' })).toBe('Changed just now.');
    expect(t('Changed {when}, by {who}.', { when: '1 λ.' })).toBe('Changed 1 λ., by {who}.');
  });

  it('fills a missing value (null or undefined) as nothing', () => {
    expect(t('{count} approved', { count: null })).toBe(' approved');
    expect(t('{count} approved', { count: undefined })).toBe(' approved');
  });

  it('marks text for the catalogue without translating it', () => {
    activeLanguage.set('el');
    expect(msg('Orders')).toBe('Orders');
  });

  it('picks Greek only for a Greek browser', () => {
    expect(browserLanguage(['el-GR', 'en-US'])).toBe('el');
    expect(browserLanguage(['el'])).toBe('el');
    expect(browserLanguage(['de-DE', 'el-GR'])).toBe('en');
    expect(browserLanguage([])).toBe('en');
  });

  it('every catalogue key has a Greek text', () => {
    for (const [key, value] of Object.entries(EL as Record<string, string>)) {
      expect(value.trim(), key).not.toBe('');
    }
  });
});

describe('date words follow the console language, never the browser', () => {
  const NOW = new Date('2026-09-28T12:00:00Z'); // a Monday

  afterEach(() => {
    activeLanguage.set('en');
    activeFormat.set(browserFormat());
  });

  it('keeps the region for an English console in a Greek region', () => {
    activeFormat.set({ locale: 'el-GR', timeZone: 'UTC', dateStyle: 'iso' });
    activeLanguage.set('en');
    expect(wordsLocale()).toMatch(/^en/);
    expect(sessionLabel('2026-09-25', NOW)).toBe('Friday');
    expect(formatWeekday('2026-09-25T12:00:00Z')).toBe('Fri');
    expect(formatLongDay('2026-09-25T12:00:00Z')).toContain('September');
  });

  it('writes Greek weekday and month names in a Greek console', () => {
    activeFormat.set({ locale: 'en-US', timeZone: 'UTC', dateStyle: 'iso' });
    activeLanguage.set('el');
    expect(wordsLocale()).toMatch(/^el/);
    expect(sessionLabel('2026-09-25', NOW)).toBe('Παρασκευή');
    expect(sessionLabel('2026-09-28', NOW)).toBe('Σήμερα');
    expect(sessionPhrase('2026-09-28', NOW)).toBe('σήμερα');
    expect(formatLongDay('2026-09-25T12:00:00Z')).toContain('Σεπτεμβρίου');
  });

  it('uses the chosen region when it already speaks the console language', () => {
    activeFormat.set({ locale: 'en-GB', timeZone: 'UTC', dateStyle: 'iso' });
    activeLanguage.set('en');
    expect(wordsLocale()).toBe('en-GB');
  });
});

describe('Another language (REQ-QUAL-I18N-6)', () => {
  afterEach(() => activeLanguage.set('en'));

  it('comes from the list and its catalogue, not from code', () => {
    expect(LANGUAGES).toEqual(languages);
    addCatalogue('de', { Today: 'Heute', '{count} approved': '{count} genehmigt' });
    activeLanguage.set('de');
    expect(t('Today')).toBe('Heute');
    expect(t('{count} approved', { count: 4 })).toBe('4 genehmigt');
    expect(t('Orders')).toBe('Orders');
  });

  it('loads the catalogue of a listed language, and none for English', async () => {
    await expect(loadLanguage('en')).resolves.toBeUndefined();
    await loadLanguage('el');
    activeLanguage.set('el');
    expect(t('Today')).toBe('Σήμερα');
  });
});
