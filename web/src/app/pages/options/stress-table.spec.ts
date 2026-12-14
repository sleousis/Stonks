import { TestBed } from '@angular/core/testing';

import type { StressGridView } from '../../api/models';
import { StressTable, moveLabel, shiftLabel } from './stress-table';

const GRID: StressGridView = {
  vol_shifts: [-0.1, 0, 0.1],
  rows: [
    { spot_move: -0.2, profits: [-300, -280, -250] },
    { spot_move: 0, profits: [-60, 0, 55] },
    { spot_move: 0.2, profits: [900, 920, 940] },
  ],
  worst: -300,
};

describe('StressTable', () => {
  it('labels moves and shifts', () => {
    expect(moveLabel(-0.2)).toBe('-20%');
    expect(moveLabel(0.05)).toBe('+5%');
    expect(shiftLabel(0.1)).toBe('+10');
    expect(shiftLabel(-0.1)).toBe('-10');
    expect(shiftLabel(0)).toBe('0');
  });

  it('renders the grid and marks the worst cell', () => {
    TestBed.configureTestingModule({ imports: [StressTable] });
    const fixture = TestBed.createComponent(StressTable);
    fixture.componentRef.setInput('grid', GRID);
    fixture.componentRef.setInput('currency', 'USD');
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const heads = [...el.querySelectorAll('thead th')].map((h) => h.textContent!.trim());
    expect(heads).toEqual(['Price move', 'Vol -10 pts', 'Vol 0 pts', 'Vol +10 pts']);
    expect(el.querySelectorAll('tbody tr').length).toBe(3);
    const worst = el.querySelector('td.worst')!;
    expect(worst.textContent).toContain('300.00');
    expect(el.querySelector('.note')!.textContent).toContain('-$300.00');
  });
});
