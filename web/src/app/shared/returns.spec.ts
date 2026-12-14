import { ratesLine, returnCovers, returnFigure } from './returns';
import { formatDate } from '../core/format/format';

const TWR = {
  method: 'TWR' as const,
  value: 0.051,
  start_day: '2026-01-02',
  end_day: '2026-07-02',
  annualized: false,
  label: 'TWR 2026-01-02 to 2026-07-02',
};

describe('return labels (REQ-BOOKS-PNL-10)', () => {
  it('names the method and the days, and annualized only when it is', () => {
    const days = `${formatDate('2026-01-02')} to ${formatDate('2026-07-02')}`;
    expect(returnCovers(TWR)).toBe(`TWR, ${days}`);
    expect(returnCovers({ ...TWR, method: 'MWR', annualized: true })).toBe(
      `MWR, ${days}, annualized`,
    );
    expect(returnFigure(TWR)).toBe('TWR +5.1%');
    expect(returnFigure({ ...TWR, method: 'MWR', annualized: true })).toBe('MWR +5.1% annualized');
  });

  it('dates the exchange rates, and says nothing when none was needed', () => {
    expect(ratesLine(null, null)).toBeNull();
    expect(ratesLine('2026-03-02')).toBe(`Exchange rates of ${formatDate('2026-03-02')}.`);
    expect(ratesLine('2026-03-02', '2026-03-09')).toContain('from');
  });
});
