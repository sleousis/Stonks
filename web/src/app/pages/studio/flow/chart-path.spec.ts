import { chartPath } from './chart-path';

describe('chartPath (REQ-FLOW-LIVE-1)', () => {
  const at = (chart: (number | boolean | null)[]) =>
    chartPath(
      chart,
      (i) => i * 10,
      (v) => v,
    );

  it('joins the days that have a number', () => {
    expect(at([1, 2, 3])).toBe('M0.0,1.0L10.0,2.0L20.0,3.0');
  });

  it('leaves a gap where a day has none, so no line runs through an unknown value', () => {
    expect(at([null, 1, 2, null, null, 4, 5])).toBe('M10.0,1.0L20.0,2.0M50.0,4.0L60.0,5.0');
  });

  it('marks a day with a number between two without as a dot', () => {
    expect(at([1, 2, null, 4, null])).toBe('M0.0,1.0L10.0,2.0M30.0,4.0h0.1');
  });

  it('is empty with no numbers', () => {
    expect(at([null, true, false])).toBe('');
  });
});
