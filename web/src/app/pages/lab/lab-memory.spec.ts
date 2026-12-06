import {
  ADVANCED_KEY,
  LAST_KEY,
  memoryWindow,
  readAdvancedOpen,
  readLabMemory,
  rememberLabInputs,
  windowFromMemory,
  windowWords,
  writeAdvancedOpen,
} from './lab-memory';

const TODAY = new Date(Date.UTC(2026, 11, 6));

describe('lab memory (ux-ease flow 4)', () => {
  beforeEach(() => {
    localStorage.removeItem(LAST_KEY);
    localStorage.removeItem(ADVANCED_KEY);
    localStorage.removeItem('stonks.lab.view');
  });

  it('keeps a window that ends today as a number of months, so it rolls forward', () => {
    expect(memoryWindow('2025-12-06', '2026-12-06', TODAY)).toEqual({ months: 12 });
    expect(memoryWindow('2026-06-06', '2026-12-06', TODAY)).toEqual({ months: 6 });
    expect(memoryWindow('2024-01-02', '2025-01-02', TODAY)).toEqual({
      start: '2024-01-02',
      end: '2025-01-02',
    });
    expect(windowFromMemory({ months: 3 }, TODAY)).toEqual({
      start: '2026-09-06',
      end: '2026-12-06',
    });
    expect(windowFromMemory({ start: '2024-01-02', end: '2025-01-02' }, TODAY)).toEqual({
      start: '2024-01-02',
      end: '2025-01-02',
    });
    // Nothing kept: the last 12 months.
    expect(windowFromMemory({}, TODAY)).toEqual({ start: '2025-12-06', end: '2026-12-06' });
  });

  it('says the window in words', () => {
    expect(windowWords({ months: 12 })).toBe('the last 12 months');
    expect(windowWords({ months: 1 })).toBe('the last month');
    expect(windowWords({ start: '2024-01-02', end: '2025-01-02' })).toBe(
      '2024-01-02 to 2025-01-02',
    );
  });

  it('remembers the last strategy, basket, suite and window in this browser', () => {
    expect(readLabMemory()).toEqual({});
    rememberLabInputs(
      {
        classPath: 'a:Momentum',
        tickers: 'AAA.US, BBB.US',
        universeId: '',
        suite: 'promotion',
        start: '2025-12-06',
        end: '2026-12-06',
      },
      TODAY,
    );
    expect(readLabMemory()).toEqual({
      classPath: 'a:Momentum',
      tickers: 'AAA.US, BBB.US',
      universeId: '',
      suite: 'promotion',
      months: 12,
    });
    // A custom suite keeps the last named one.
    rememberLabInputs({ classPath: 'a:Momentum', suite: 'custom' }, TODAY);
    expect(readLabMemory().suite).toBe('promotion');
  });

  it('ignores a broken entry', () => {
    localStorage.setItem(LAST_KEY, '{not json');
    expect(readLabMemory()).toEqual({});
    localStorage.setItem(LAST_KEY, JSON.stringify({ suite: 'nonsense', months: -2 }));
    expect(readLabMemory()).toEqual({});
  });

  it('remembers whether Advanced is open, reading the old view choice once', () => {
    expect(readAdvancedOpen()).toBe(false);
    localStorage.setItem('stonks.lab.view', 'advanced');
    expect(readAdvancedOpen()).toBe(true);
    writeAdvancedOpen(false);
    expect(readAdvancedOpen()).toBe(false);
    writeAdvancedOpen(true);
    expect(readAdvancedOpen()).toBe(true);
  });
});
