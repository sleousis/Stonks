import { TestBed } from '@angular/core/testing';

import type { GapMonthView } from '../../api/models';
import { GapMonths, gapBars, monthName } from './gap-months';

const MONTH: GapMonthView = {
  month: '2027-03',
  sessions: 21,
  gap_bps: -42,
  limit_bps: 10,
  explained: true,
  verdict: 'Explained',
  parts: [
    { part: 'costs', bps: -40 },
    { part: 'price', bps: 20 },
    { part: 'currency', bps: 0 },
    { part: 'unexplained', bps: 0 },
  ],
};

describe('gapBars', () => {
  it('draws a cost to the left of the middle and a gain to the right', () => {
    const [costs, price] = gapBars(MONTH);
    expect(costs).toMatchObject({ left: 0, width: 50 });
    expect(price).toMatchObject({ left: 50, width: 25 });
  });

  it('leaves out a cause of nothing, but always shows what has no cause', () => {
    expect(gapBars(MONTH).map((b) => b.part)).toEqual(['costs', 'price', 'unexplained']);
  });
});

describe('GapMonths', () => {
  function render(months: GapMonthView[]): HTMLElement {
    const fixture = TestBed.createComponent(GapMonths);
    fixture.componentRef.setInput('months', months);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('opens the newest month and says whether each is explained', () => {
    const el = render([MONTH, { ...MONTH, month: '2027-02', explained: false }]);
    const [first, second] = [...el.querySelectorAll('details')];
    expect(first.open).toBe(true);
    expect(second.open).toBe(false);
    expect(first.querySelector('summary')!.textContent).toContain(monthName('2027-03'));
    expect(first.querySelector('summary')!.textContent).toContain('Explained');
    expect(second.querySelector('summary')!.textContent).toContain('Not explained');
    expect(second.textContent).toContain('trading goes on');
  });
});
