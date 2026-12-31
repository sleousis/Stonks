import { TestBed } from '@angular/core/testing';

import type { PnlRowView, TrialRerunView } from '../../api/models';
import { rerunSeries } from './tearsheet-data';
import { TrialRerun } from './trial-rerun';

const RERUN: TrialRerunView = {
  since: '2026-03-02',
  through: '2026-03-20',
  ran_at: '2026-03-21T09:00:00Z',
  missing: null,
  points: [
    { day: '2026-03-02', growth: 1 },
    { day: '2026-03-20', growth: 0.93 },
  ],
  moves: [{ day: '2026-03-10', old: 1.1, new: 1.04, found_at: '2026-03-21T09:00:00Z' }],
};
const row = (day: string, total_value: number) =>
  ({ day, total_value, drawdown: 0 }) as unknown as PnlRowView;

describe('rerunSeries', () => {
  it('leaves from the test book value on the day the rerun starts', () => {
    const [line] = rerunSeries(RERUN, [row('2026-03-02', 10_000), row('2026-03-20', 9_500)], 'USD');
    expect(line.points.map((p) => p.value)).toEqual([10_000, expect.closeTo(9_300, 6)]);
    expect(line).toMatchObject({ dashed: true, currency: 'USD' });
  });

  it('draws nothing before the first rerun', () => {
    expect(rerunSeries(null, [row('2026-03-02', 1)], 'USD')).toEqual([]);
  });
});

describe('TrialRerun', () => {
  function render(rerun: TrialRerunView): string {
    const fixture = TestBed.createComponent(TrialRerun);
    fixture.componentRef.setInput('rerun', rerun);
    fixture.detectChanges();
    return (fixture.nativeElement as HTMLElement).textContent!;
  }

  it('names each day that corrected data moved, before and now (REQ-LEAD-GAP-9)', () => {
    const text = render(RERUN);
    expect(text).toContain('+10.00%');
    expect(text).toContain('+4.00%');
    expect(text).toContain('counts as no new test');
  });

  it('says when nothing moved, and when the last rerun failed', () => {
    expect(render({ ...RERUN, moves: [] })).toContain('No past day has moved');
    const failed = render({ ...RERUN, moves: [], missing: 'x' });
    expect(failed).toContain('the last one failed');
    expect(failed).not.toContain('No past day has moved');
    const never = render({ ...RERUN, points: [], moves: [], missing: 'x' });
    expect(never).toContain('there is no line yet');
  });
});
