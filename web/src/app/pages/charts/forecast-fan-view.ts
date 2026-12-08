/**
 * Geometry for the forecast fan (REQ-ADV-FCAST-13): the quantile bands of
 * the next closes as SVG paths in a fixed view box. Pure, so it is tested
 * without a browser.
 */
import type { ForecastFanView } from '../../api/models';
import { t } from '../../core/i18n/translate';

export const FAN_WIDTH = 320;
export const FAN_HEIGHT = 160;
const PAD = 8;

export interface FanGeometry {
  /** Outer band (lowest to highest level) and inner band, as closed paths. */
  outer: string;
  inner: string;
  /** The median line, starting at the last close. */
  median: string;
  low: number;
  high: number;
}

function scaleY(value: number, low: number, high: number): number {
  const span = high - low || 1;
  return PAD + (FAN_HEIGHT - 2 * PAD) * (1 - (value - low) / span);
}

function scaleX(step: number, horizon: number): number {
  return PAD + ((FAN_WIDTH - 2 * PAD) * step) / Math.max(horizon, 1);
}

function band(fan: ForecastFanView, lo: number, hi: number, low: number, high: number): string {
  const start = `${scaleX(0, fan.horizon)},${scaleY(fan.last_close, low, high)}`;
  const top = fan.steps.map(
    (s) => `${scaleX(s.step, fan.horizon)},${scaleY(s.quantiles[hi], low, high)}`,
  );
  const bottom = fan.steps
    .map((s) => `${scaleX(s.step, fan.horizon)},${scaleY(s.quantiles[lo], low, high)}`)
    .reverse();
  return `M${start} L${top.join(' L')} L${bottom.join(' L')} Z`;
}

export function fanGeometry(fan: ForecastFanView): FanGeometry | null {
  const n = fan.levels.length;
  if (!fan.steps.length || n < 3) return null;
  const values = [fan.last_close, ...fan.steps.flatMap((s) => s.quantiles)];
  const low = Math.min(...values);
  const high = Math.max(...values);
  const mid = fan.levels.findIndex((l) => Math.abs(l - 0.5) < 1e-9);
  const median = [
    `${scaleX(0, fan.horizon)},${scaleY(fan.last_close, low, high)}`,
    ...fan.steps.map(
      (s) => `${scaleX(s.step, fan.horizon)},${scaleY(s.quantiles[mid], low, high)}`,
    ),
  ];
  return {
    outer: band(fan, 0, n - 1, low, high),
    inner: band(fan, 1, n - 2, low, high),
    median: `M${median.join(' L')}`,
    low,
    high,
  };
}

/** One sentence a screen reader and a phone read instead of the picture. */
export function fanSummary(fan: ForecastFanView): string {
  const last = fan.steps.at(-1);
  if (!last) return t('No forecast.');
  const n = fan.levels.length;
  const mid = fan.levels.findIndex((l) => Math.abs(l - 0.5) < 1e-9);
  const f = (v: number) => v.toLocaleString('en', { maximumFractionDigits: 2 });
  return t(
    'In {days} trading days the {model} model puts the close near {mid}, with {share}% of its outcomes between {low} and {high}. Last close {last}.',
    {
      days: fan.horizon,
      model: fan.model,
      mid: f(last.quantiles[mid]),
      share: Math.round((fan.levels[n - 1] - fan.levels[0]) * 100),
      low: f(last.quantiles[0]),
      high: f(last.quantiles[n - 1]),
      last: f(fan.last_close),
    },
  );
}
