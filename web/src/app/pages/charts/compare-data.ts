import type { CompareSeriesView, CompareView } from '../../api/models';
import { MISSING, formatDate, formatNumber, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { CATEGORICAL_LINES, type ChartSeries } from '../../shared/chart/chart-engine';

/** Tickers you can add next to the chart's own (six lines in all). */
export const MAX_COMPARED = CATEGORICAL_LINES.length - 1;

/** Windows the rolling Sharpe can use, in daily bars. */
export const SHARPE_WINDOWS = [
  { bars: 63, label: msg('3M') },
  { bars: 126, label: msg('6M') },
  { bars: 252, label: msg('1Y') },
] as const;
export type SharpeWindow = (typeof SHARPE_WINDOWS)[number]['bars'];

/** Tickers typed in a box or read from `?vs=`: split on commas or spaces, upper case, once each. */
export function parseTickers(text: string | null | undefined): string[] {
  const out: string[] = [];
  for (const raw of (text ?? '').split(/[\s,]+/)) {
    const t = raw.trim().toUpperCase();
    if (t && t.length <= 40 && !out.includes(t)) out.push(t);
  }
  return out;
}

/** `compared` plus `add`, without the chart's own ticker, at most MAX_COMPARED. */
export function addTickers(own: string, compared: readonly string[], add: readonly string[]) {
  const out = [...compared];
  for (const t of add) {
    if (t !== own && !out.includes(t) && out.length < MAX_COMPARED) out.push(t);
  }
  return out;
}

/** Every ticker rebased to 100, one categorical line each, the chart's own first. */
export function compareSeries(view: CompareView): ChartSeries[] {
  return view.series.map((s, i) => {
    const style = CATEGORICAL_LINES[i % CATEGORICAL_LINES.length];
    return {
      id: `cmp-${s.ticker}`,
      label: s.ticker,
      kind: 'line',
      color: style.color,
      dashed: style.dashed,
      format: 'number',
      points: s.points.map((p) => ({ time: p.time, value: p.value })),
    };
  });
}

/** The chart's own ticker: rolling Sharpe on top, drawdown below. */
export function performanceSeries(series: CompareSeriesView, window: number): ChartSeries[] {
  return [
    {
      id: 'sharpe',
      label: t('Rolling Sharpe ({window} days)', { window }),
      kind: 'line',
      color: 'primary',
      format: 'number',
      points: series.rolling_sharpe.map((p) => ({ time: p.time, value: p.value })),
    },
    {
      id: 'drawdown',
      label: t('Drawdown'),
      kind: 'area',
      color: 'loss',
      pane: 1,
      format: 'percent',
      points: series.drawdown.map((p) => ({ time: p.time, value: p.value })),
    },
  ];
}

/** A change with the digits of the figure under the title (U-23), the one empty
 * mark when unknown (F115). */
const signed = (v: number | null | undefined) =>
  v === null || v === undefined ? MISSING : formatPercent(v, { signed: true });

/** One or two sentences with the takeaway, for screen readers. */
export function compareSummary(view: CompareView): string {
  if (!view.series.length || !view.start) return t('No prices to compare in this range.');
  const parts = view.series.map(
    (s) => `${s.ticker} ${s.total_return == null ? t('not available') : signed(s.total_return)}`,
  );
  const missing = view.missing.length
    ? ` ${t('No prices for {tickers}.', { tickers: view.missing.join(', ') })}`
    : '';
  return (
    t('Rebased to 100 on {date}: {changes}.', {
      date: formatDate(view.start),
      changes: parts.join(', '),
    }) + missing
  );
}

export function performanceSummary(series: CompareSeriesView, window: number): string {
  const sharpe =
    series.sharpe === null || series.sharpe === undefined
      ? t('not enough days yet for a {window}-day Sharpe', { window })
      : t('rolling Sharpe {sharpe} over {window} days', {
          sharpe: formatNumber(series.sharpe, { digits: 2 }),
          window,
        });
  const worst =
    series.max_drawdown === null || series.max_drawdown === undefined
      ? ''
      : `, ${t('worst drawdown {value}', { value: formatPercent(series.max_drawdown, { digits: 1 }) })}`;
  return `${series.ticker}: ${sharpe}${worst}.`;
}

/** A row of the figures table under the compare chart. */
export interface CompareRow {
  ticker: string;
  change: string;
  worst: string;
  sharpe: string;
  tone: 'gain' | 'loss' | '';
}

export function compareRows(view: CompareView): CompareRow[] {
  return view.series.map((s) => ({
    ticker: s.ticker,
    change: signed(s.total_return),
    worst:
      s.max_drawdown === null || s.max_drawdown === undefined
        ? MISSING
        : formatPercent(s.max_drawdown, { digits: 1 }),
    sharpe:
      s.sharpe === null || s.sharpe === undefined ? MISSING : formatNumber(s.sharpe, { digits: 2 }),
    tone: !s.total_return ? '' : s.total_return > 0 ? 'gain' : 'loss',
  }));
}
