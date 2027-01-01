import { TestBed } from '@angular/core/testing';

import { DisplayPrefs } from './display-prefs';

describe('DisplayPrefs', () => {
  it('lets the sample wrap between its figures, never inside one (WCAG 1.4.10)', () => {
    const fixture = TestBed.createComponent(DisplayPrefs);
    fixture.detectChanges();
    const sample = (fixture.nativeElement as HTMLElement).querySelector('#pref-sample')!;
    const whole = [...sample.querySelectorAll('.whole')].map((e) => e.textContent!);
    expect(whole).toContain('+4.25%');
    expect(whole).toContain('2026-09-26');
    expect(whole.length).toBeGreaterThanOrEqual(4);
  });
});
