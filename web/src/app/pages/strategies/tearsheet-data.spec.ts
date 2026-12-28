import type { PnlRowView } from '../../api/models';
import { formatDate } from '../../core/format/format';
import { curveSummary } from './tearsheet-data';

function row(day: string, value: number, drawdown: number): PnlRowView {
  return {
    day,
    total_value: value,
    daily_change: null,
    daily_return: null,
    cumulative_return: value / 10_000 - 1,
    drawdown,
  };
}

const CURVE: PnlRowView[] = [
  row('2026-08-31', 10_000, 0),
  row('2026-09-10', 9_400, -0.06),
  row('2026-09-25', 10_300, -0.01),
];

describe('curveSummary (REQ-STRAT-UI-13)', () => {
  it('reads the chart out: its dates, final return, worst drop and its day', () => {
    const text = curveSummary(CURVE);
    expect(text).toContain(formatDate('2026-08-31'));
    expect(text).toContain(formatDate('2026-09-25'));
    expect(text).toContain('+3.00%');
    expect(text).toContain(`Worst drawdown -6.00%, on ${formatDate('2026-09-10')}.`);
  });

  it('leaves the return out while it is too early to quote', () => {
    const text = curveSummary(CURVE, true);
    expect(text).not.toContain('+3.00%');
    expect(text).toContain('Worst drawdown -6.00%');
  });

  it('says a book that never fell had no drawdown, without a day', () => {
    const text = curveSummary([row('2026-08-31', 10_000, 0), row('2026-09-01', 10_100, 0)]);
    expect(text).toContain('Worst drawdown 0.00%.');
  });

  it('says when there is no history yet', () => {
    expect(curveSummary([])).toBe('No trial history yet.');
  });
});
