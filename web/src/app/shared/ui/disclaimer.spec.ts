import { TestBed } from '@angular/core/testing';

import { Disclaimer } from './disclaimer';
import type { DisclaimerKind } from './disclaimer-copy';

describe('Disclaimer (REQ-QUAL-COMP-1, REQ-QUAL-COMP-2)', () => {
  function render(kind?: DisclaimerKind): HTMLElement {
    const fixture = TestBed.createComponent(Disclaimer);
    if (kind) fixture.componentRef.setInput('kind', kind);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('says it is not advice, that the past is no promise and that money can be lost', () => {
    const text = render().querySelector('[role="note"]')!.textContent!;
    expect(text).toContain('Not financial advice.');
    expect(text).toContain('Past results do not predict future ones');
    expect(text).toContain('you can lose money');
    expect(text).toContain('Backtest and paper results are simulated.');
  });

  it('marks trial results as simulated, never with a money stamp', () => {
    const el = render('paper');
    expect(el.textContent).toContain('simulated with paper money, not real trades');
    expect(el.querySelector('app-mode-stamp')).toBeNull();
  });
});
