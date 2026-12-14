import type { PnlRowView } from '../../api/models';
import { formatDate, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import type { ChartSeries } from '../../shared/chart/chart-engine';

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

export function curveSummary(curve: readonly PnlRowView[]): string {
  const first = curve[0];
  const last = curve.at(-1);
  if (!first || !last) return t('No trial history yet.');
  const worst = Math.min(...curve.map((r) => r.drawdown));
  return (
    t('Test book value from {from} to {to}: {change}.', {
      from: formatDate(first.day),
      to: formatDate(last.day),
      change: formatPercent(last.cumulative_return ?? 0, { signed: true }),
    }) +
    ' ' +
    t('Worst drawdown {dd}.', { dd: formatPercent(worst) })
  );
}
