import type { PnlRowView, TearSheetView, TrialRerunView } from '../../api/models';
import { MISSING, formatDate, formatNumber, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import type { ChartSeries } from '../../shared/chart/chart-engine';
import { earlyWords } from '../../shared/strategy-figures';

export {
  MONTHS,
  type MonthCell,
  type MonthReturnLike,
  type YearRow,
  yearRows,
} from '../../shared/ui/monthly-returns';

/**
 * Trial days before ratios like CAGR, Sharpe and Sortino mean anything
 * (about three months). Before that pages say "Too early to tell" (R09).
 */
export const DAYS_FOR_RATIOS = 63;
export const TOO_EARLY = msg('Too early to tell');

/** The test book value as a line with its drawdown below (paper money: never brass). */
export function curveSeries(
  curve: readonly PnlRowView[],
  currency: string | null | undefined,
): ChartSeries[] {
  return [
    {
      id: 'value',
      label: t('Test book value'),
      kind: 'line',
      color: 'primary',
      format: 'money',
      currency,
      points: curve.map((r) => ({ time: r.day, value: r.total_value })),
    },
    {
      id: 'drawdown',
      label: t('Drawdown'),
      kind: 'area',
      color: 'loss',
      pane: 1,
      format: 'percent',
      points: curve.map((r) => ({ time: r.day, value: r.drawdown })),
    },
  ];
}

/**
 * The version on trial, rerun once a week with today's data
 * (REQ-LEAD-GAP-9), from the test book's value on the day the rerun starts
 * so the two lines leave from one point. Empty before the first rerun.
 */
export function rerunSeries(
  rerun: TrialRerunView | null | undefined,
  curve: readonly PnlRowView[],
  currency: string | null | undefined,
): ChartSeries[] {
  const points = rerun?.points ?? [];
  if (points.length < 2 || !curve.length) return [];
  const first = curve[0].day;
  const shared = points.filter((p) => p.day >= first);
  if (shared.length < 2) return [];
  const from = [...curve].reverse().find((r) => r.day <= shared[0].day) ?? curve[0];
  const scale = from.total_value / shared[0].growth;
  return [
    {
      id: 'rerun',
      label: t("Rerun with today's data"),
      kind: 'line',
      color: 'ink',
      dashed: true,
      format: 'money',
      currency,
      points: shared.map((p) => ({ time: p.day, value: p.growth * scale })),
    },
  ];
}

export interface ResultTile {
  label: string;
  value: string;
  help: string | false;
}

/**
 * The figures of a tear sheet, one list for the strategy page and the
 * printable sheet. With too few trial days the return and the Sharpe ratio
 * say "Day 12 of at least 63" (REQ-STRAT-STATE-4) and the drop, the
 * volatility and the other ratios say it is too early (U-06).
 */
export function resultTiles(sheet: TearSheetView): ResultTile[] {
  const p = sheet.paper;
  const pct = (v: number | null | undefined, signed = false) =>
    v == null ? MISSING : formatPercent(v, { signed });
  const num = (v: number | null | undefined) =>
    v == null ? MISSING : formatNumber(v, { digits: 2 });
  const day = earlyWords(sheet.figures);
  const tried = sheet.strategy.n_trials;
  // Ratios over a few weeks say nothing: CAGR +109% after 10 days (R09).
  const early = p.days < DAYS_FOR_RATIOS || day !== null;
  return [
    { label: msg('Total return'), value: day ?? pct(p.total_return, true), help: 'total_return' },
    { label: 'CAGR', value: early ? t(TOO_EARLY) : pct(p.cagr, true), help: 'cagr' },
    { label: 'Sharpe', value: day ?? (early ? t(TOO_EARLY) : num(p.sharpe)), help: 'sharpe' },
    // How many settings the lab ever tried for it: a Sharpe never stands without it (P2).
    { label: msg('Settings tried'), value: tried ? formatNumber(tried) : MISSING, help: 'trials' },
    { label: 'Sortino', value: early ? t(TOO_EARLY) : num(p.sortino), help: 'sortino' },
    {
      label: msg('Worst drop'),
      value: early ? t(TOO_EARLY) : pct(p.max_drawdown),
      help: 'max_drawdown',
    },
    {
      label: msg('Volatility'),
      value: early ? t(TOO_EARLY) : pct(p.volatility),
      help: 'volatility',
    },
    { label: msg('Days on trial'), value: formatNumber(p.days), help: false },
    { label: msg('Trades'), value: formatNumber(p.trades + sheet.book_trades), help: false },
  ];
}

/** The curve in words; `early` leaves the return out. */
export function curveSummary(curve: readonly PnlRowView[], early = false): string {
  const first = curve[0];
  const last = curve.at(-1);
  if (!first || !last) return t('No trial history yet.');
  // The worst drop and the day it was reached, for people who cannot see
  // the chart (REQ-STRAT-UI-13).
  const low = curve.reduce((w, r) => (r.drawdown < w.drawdown ? r : w), first);
  const days = { from: formatDate(first.day), to: formatDate(last.day) };
  return (
    (early
      ? t('Test book value from {from} to {to}.', days)
      : t('Test book value from {from} to {to}: {change}.', {
          ...days,
          change: formatPercent(last.cumulative_return ?? 0, { signed: true }),
        })) +
    ' ' +
    (low.drawdown < 0
      ? t('Worst drawdown {dd}, on {day}.', {
          dd: formatPercent(low.drawdown),
          day: formatDate(low.day),
        })
      : t('Worst drawdown {dd}.', { dd: formatPercent(0) }))
  );
}
