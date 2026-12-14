import { TestBed } from '@angular/core/testing';

import { ResearchOnly } from './research-only';

describe('ResearchOnly (ADV-XC-4, LAB-UI-4)', () => {
  function render(kind?: 'research' | 'simulated' | 'hypothetical'): HTMLElement {
    const fixture = TestBed.createComponent(ResearchOnly);
    if (kind) fixture.componentRef.setInput('kind', kind);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('says research only, nothing trades, as one note', () => {
    const el = render();
    expect(el.querySelector('[role="note"]')!.textContent).toBe('Research only, nothing trades.');
  });

  it('labels lab results as simulated research, never with a money stamp', () => {
    const el = render('simulated');
    expect(el.textContent).toBe('Simulated research on past prices, nothing trades.');
    expect(el.querySelector('app-mode-stamp')).toBeNull();
  });

  it('says in one line that returns are hypothetical and no promise (REQ-LAB-UI-5)', () => {
    const el = render('hypothetical');
    expect(el.querySelectorAll('p')).toHaveLength(1);
    const text = el.textContent!;
    expect(text).toContain('Simulated research, nothing trades.');
    expect(text).toContain('hypothetical');
    expect(text).toContain('past prices with estimated costs');
    expect(text).toContain('do not promise future returns');
  });
});
