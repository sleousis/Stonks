import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { UnconfirmedCash } from './unconfirmed-cash';

describe('UnconfirmedCash (REQ-LEAD-CASH-5)', () => {
  function render(moves: { day: string; amount: number }[]) {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(UnconfirmedCash);
    fixture.componentRef.setInput('moves', moves);
    fixture.componentRef.setInput('currency', 'EUR');
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('stays away while every deposit is confirmed', () => {
    expect(render([]).textContent!.trim()).toBe('');
  });

  it('names the newest days, asks for no typed deposit and points to a statement file', () => {
    const el = render([
      { day: '2026-01-05', amount: 100 },
      { day: '2026-04-05', amount: 400 },
      { day: '2026-02-05', amount: 200 },
      { day: '2026-03-05', amount: 300 },
    ]);
    expect(el.textContent).toContain('Cash went up, not confirmed as a deposit');
    const rows = [...el.querySelectorAll('li')].map((r) => r.textContent!);
    expect(rows.length).toBe(3);
    expect(rows[0]).toContain('400.00');
    expect(el.textContent).toContain('And 1 more.');
    expect(el.querySelector('input')).toBeNull();
    expect(el.querySelector('a')!.getAttribute('href')).toBe('/connections/import');
  });
});
