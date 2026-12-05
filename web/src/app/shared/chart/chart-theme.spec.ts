import { CHART_FALLBACK, readChartTheme } from './chart-theme';

describe('readChartTheme', () => {
  it('falls back to the light tokens when none can be read', () => {
    const doc = document.implementation.createHTMLDocument('x');
    const theme = readChartTheme(doc);
    expect(theme.background).toBe(CHART_FALLBACK.bg);
    expect(theme.colors.primary).toBe('#2a3ee0');
    expect(theme.colors.gain).toBe('#0a7a52');
    expect(theme.colors.loss).toBe('#c22d2d');
    expect(theme.colors.brass).toBe('#8a5f0c');
    expect(theme.font).toContain('Martian Mono');
  });

  it('reads the tokens of the current theme first', () => {
    document.documentElement.style.setProperty('--accent', '#8d9bff');
    try {
      expect(readChartTheme(document).colors.primary).toBe('#8d9bff');
    } finally {
      document.documentElement.style.removeProperty('--accent');
    }
  });
});
