import {
  MISSING,
  activeFormat,
  browserFormat,
  columnDigits,
  formatAgo,
  formatAgoFull,
  formatDateTime,
  formatDuration,
  formatMs,
  formatRatio,
  formatSignificant,
  humanizeTag,
  parseInstant,
} from './format';

describe('table formatters', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-US', timeZone: 'UTC', dateStyle: 'iso' }));
  afterEach(() => activeFormat.set(browserFormat()));

  describe('parseInstant', () => {
    it('reads a timestamp with no zone as UTC, not browser local time', () => {
      expect(parseInstant('2026-12-06T18:23:00')?.toISOString()).toBe('2026-12-06T18:23:00.000Z');
      expect(parseInstant('2026-12-06 18:23:00.123456')?.toISOString()).toBe(
        '2026-12-06T18:23:00.123Z',
      );
    });

    it('keeps an explicit zone', () => {
      expect(parseInstant('2026-12-06T18:23:00+02:00')?.toISOString()).toBe(
        '2026-12-06T16:23:00.000Z',
      );
      expect(parseInstant('2026-12-06T18:23:00Z')?.toISOString()).toBe('2026-12-06T18:23:00.000Z');
    });

    it('returns null for missing or bad input', () => {
      expect(parseInstant(null)).toBeNull();
      expect(parseInstant('')).toBeNull();
      expect(parseInstant('soon')).toBeNull();
    });

    it('is used by the time formatters', () => {
      activeFormat.set({ locale: 'en-US', timeZone: 'Europe/Berlin', dateStyle: 'iso' });
      expect(formatDateTime('2026-12-06T18:23:00')).toBe('2026-12-06 19:23');
      const now = new Date('2026-12-06T18:25:00Z');
      expect(formatAgo('2026-12-06T18:23:00', now)).toBe('2m ago');
    });
  });

  describe('formatMs and formatDuration', () => {
    it('never says 0 ms', () => {
      expect(formatMs(0)).toBe('Under 1 s');
      expect(formatMs(850)).toBe('Under 1 s');
      expect(formatDuration('2026-12-06T10:00:00Z', '2026-12-06T10:00:00Z')).toBe('Under 1 s');
    });

    it('reads seconds, minutes and hours', () => {
      expect(formatMs(12_400)).toBe('12 s');
      expect(formatMs(3 * 60_000 + 10_000)).toBe('3 min');
      expect(formatMs(65 * 60_000)).toBe('1 h 5 min');
      expect(formatMs(2 * 3_600_000)).toBe('2 h');
      expect(formatMs(26 * 3_600_000)).toBe('1 d 2 h');
    });

    it('is the dash for missing or negative', () => {
      expect(formatMs(null)).toBe(MISSING);
      expect(formatMs(-5)).toBe(MISSING);
      expect(formatDuration(null, '2026-12-06T10:00:00Z')).toBe(MISSING);
    });
  });

  describe('formatSignificant and formatRatio', () => {
    it('keeps 3 significant digits and drops trailing zeros', () => {
      expect(formatSignificant(4.67294, 3)).toBe('4.67');
      expect(formatSignificant(80.2201, 3)).toBe('80.2');
      expect(formatSignificant(2.5, 3)).toBe('2.5');
      expect(formatSignificant(1234.6, 3)).toBe('1,235');
    });

    it('writes a ratio with an x', () => {
      expect(formatRatio(2.78049)).toBe('2.78x');
      expect(formatRatio(null)).toBe(MISSING);
    });
  });

  describe('columnDigits', () => {
    it('picks the fewest decimals that keep every distinct value distinct', () => {
      expect(columnDigits([2.1, 2.02, 0.8])).toBe(2);
      expect(columnDigits([1, 2, 3])).toBe(0);
      expect(columnDigits([1.5, 2, 3])).toBe(1);
    });

    it('honours the floor and ceiling and ignores missing values', () => {
      expect(columnDigits([1, 2, null, undefined], 2, 4)).toBe(2);
      expect(columnDigits([0.1234, 0.1236], 0, 3)).toBe(3);
      // Without exact, only distinctness counts.
      expect(columnDigits([2.1, 2.02, 0.8], 0, 4, false)).toBe(1);
      expect(columnDigits([])).toBe(0);
    });
  });

  describe('humanizeTag', () => {
    it('turns system words into a label and keeps acronyms', () => {
      expect(humanizeTag('range_breakout')).toBe('Range breakout');
      expect(humanizeTag('min_rs_rank')).toBe('Min RS rank');
      expect(humanizeTag('etf')).toBe('ETF');
      expect(humanizeTag('min_rr')).toBe('Min R:R');
      expect(humanizeTag('atr-stop')).toBe('ATR stop');
      expect(humanizeTag('  ')).toBe('');
    });
  });

  describe('formatAgoFull', () => {
    const now = new Date('2026-12-06T18:23:00Z');

    it('gives the short text, the full time and a spoken label', () => {
      const out = formatAgoFull('2026-12-06T18:22:00Z', now);
      expect(out.text).toBe('1m ago');
      expect(out.full).toBe('2026-12-06 18:22');
      expect(out.datetime).toBe('2026-12-06T18:22:00.000Z');
      expect(out.label).toBe('1 minute ago, 2026-12-06 18:22');
    });

    it('falls back to the date after 7 days', () => {
      const out = formatAgoFull('2026-11-20T10:00:00Z', now);
      expect(out.text).toBe('2026-11-20');
    });

    it('is the dash for missing input', () => {
      expect(formatAgoFull(null, now).text).toBe(MISSING);
    });
  });
});
