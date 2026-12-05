import type { ChartTheme } from './chart-engine';

/**
 * Used only when a token cannot be read (no computed style yet, a test
 * document). They mirror the light palette in styles/_tokens.scss; keep the
 * two in step when a token changes.
 */
export const CHART_FALLBACK = {
  bg: '#f6f7f9', // --bg
  muted: '#59616e', // --muted, --chart-text
  rule: '#dfe2e8', // --rule, --chart-grid
  ink2: '#3a414c', // --ink-2
  accent: '#2a3ee0', // --accent
  up: '#0a7a52', // --up
  down: '#c22d2d', // --down
  warn: '#a14a00', // --warn
  brass: '#8a5f0c', // --brass
  violet: '#6a3fa0', // --chart-violet
  mono: "'Geist Mono', ui-monospace, 'Cascadia Mono', Menlo, Consolas, monospace", // --font-mono
} as const;

/**
 * The chart colours and type, read from the design tokens of the current
 * theme. Axis and crosshair labels are figures (prices, dates), so they are
 * set in the mono face like every other figure.
 */
export function readChartTheme(doc: Document): ChartTheme {
  const css = doc.defaultView?.getComputedStyle(doc.documentElement);
  const v = (name: string, fallback: string) => css?.getPropertyValue(name).trim() || fallback;
  const f = CHART_FALLBACK;
  return {
    background: v('--bg', f.bg),
    text: v('--chart-text', f.muted),
    grid: v('--chart-grid', f.rule),
    border: v('--rule', f.rule),
    font: v('--font-mono', f.mono),
    colors: {
      brass: v('--brass', f.brass),
      primary: v('--accent', f.accent),
      gain: v('--up', f.up),
      loss: v('--down', f.down),
      muted: v('--muted', f.muted),
      info: v('--accent', f.accent),
      warn: v('--warn', f.warn),
      violet: v('--chart-violet', f.violet),
      ink: v('--ink-2', f.ink2),
    },
  };
}
