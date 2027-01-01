import { TestBed } from '@angular/core/testing';

import type { StrategyFigures } from '../strategy-figures';
import { FiguresNote } from './figures-note';

describe('FiguresNote', () => {
  it('lets the period wrap and keeps both of its days whole (WCAG 1.4.10)', () => {
    const fixture = TestBed.createComponent(FiguresNote);
    fixture.componentRef.setInput('figures', {
      source: 'paper',
      first_day: '2026-12-21',
      as_of: '2026-12-24',
    } as StrategyFigures);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.textContent!.trim()).toBe('Paper, 2026-12-21 to 2026-12-24');
    expect([...el.querySelectorAll('.whole')].map((e) => e.textContent)).toEqual([
      '2026-12-21',
      '2026-12-24',
    ]);
  });
});
