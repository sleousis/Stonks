import { TestBed } from '@angular/core/testing';

import { EquityArea, type EquityPoint, curveParts, daySlots } from './equity-area';

const p = (day: string, value: number): EquityPoint => ({ day, value });

// 2026-03-02 is a Monday.
const FULL = [p('2026-03-05', 100), p('2026-03-06', 110), p('2026-03-09', 120)];
const MISSING = [p('2026-03-02', 100), p('2026-03-03', 110), p('2026-03-06', 120)];

describe('daySlots (REQ-BOOKS-PNL-15)', () => {
  it('leaves an empty slot for each weekday with no value', () => {
    expect(daySlots(MISSING)).toEqual([
      p('2026-03-02', 100),
      p('2026-03-03', 110),
      { day: '2026-03-04', value: null },
      { day: '2026-03-05', value: null },
      p('2026-03-06', 120),
    ]);
  });

  it('adds nothing for a quiet weekend, and keeps a value on one', () => {
    expect(daySlots(FULL)).toEqual(FULL);
    const crypto = [p('2026-03-06', 1), p('2026-03-07', 2), p('2026-03-08', 3)];
    expect(daySlots(crypto)).toEqual(crypto);
  });

  it('takes an unreadable day as it comes', () => {
    expect(daySlots([p('x', 1), p('2026-03-06', 2)])).toHaveLength(2);
  });
});

describe('curveParts', () => {
  it('draws one line when no day is missing', () => {
    expect(curveParts(daySlots(FULL), 100, 50, 0)).toHaveLength(1);
  });

  it('breaks the line at the missing days and never draws across them', () => {
    const parts = curveParts(daySlots(MISSING), 100, 50, 0);
    expect(parts.map((x) => x.line)).toEqual([
      'M0.00 50.00 L25.00 25.00',
      'M100.00 0.00 L100.00 0.00',
    ]);
    expect(parts[0].area).toBe('M0.00 50.00 L25.00 25.00 L25.00 50 L0.00 50 Z');
  });

  it('draws nothing for one value', () => {
    expect(curveParts(daySlots([p('2026-03-02', 1)]), 100, 50, 0)).toEqual([]);
  });
});

describe('EquityArea', () => {
  function render(points: EquityPoint[]) {
    const fixture = TestBed.createComponent(EquityArea);
    fixture.componentRef.setInput('points', points);
    fixture.componentRef.setInput('summary', 'From 100 to 120.');
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('shows a gap and says what it means', () => {
    const el = render(MISSING);
    expect(el.querySelectorAll('path.line')).toHaveLength(2);
    expect(el.querySelector('.gap-note')!.textContent).toContain('left blank');
  });

  it('says nothing about gaps when there are none', () => {
    const el = render(FULL);
    expect(el.querySelectorAll('path.line')).toHaveLength(1);
    expect(el.querySelector('.gap-note')).toBeNull();
  });
});
