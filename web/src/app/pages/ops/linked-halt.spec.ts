import { TestBed } from '@angular/core/testing';

import type { HaltView } from '../../api/models';
import { LinkedHalt } from './linked-halt';

const HALT = {
  id: 7,
  kind: 'kill',
  scope: 'portfolio',
  halt: 'all',
  reason: 'Stopped by me',
  tripped_by: 'user:usr_x',
  tripped_at: '2026-04-01T20:00:00Z',
  cleared_at: null,
  cleared_by: null,
  clear_reason: null,
  active: true,
} as unknown as HaltView;

describe('LinkedHalt (REQ-UX-XAREA-2, REQ-UX-AUDIT-1)', () => {
  function render(id: string, halts: HaltView[]) {
    TestBed.configureTestingModule({});
    const fixture = TestBed.createComponent(LinkedHalt);
    fixture.componentRef.setInput('id', id);
    fixture.componentRef.setInput('halts', halts);
    fixture.componentRef.setInput('names', new Map([['usr_x', 'Ann']]));
    fixture.detectChanges();
    return (fixture.nativeElement as HTMLElement).textContent!;
  }

  it('says what stopped, why, who did it and that it is still on', () => {
    const text = render('7', [HALT]);
    expect(text).toContain('Stopped by me');
    expect(text).toContain('Started by Ann');
    expect(text).toContain('It is still on.');
  });

  it('says who ended it and why', () => {
    const ended = {
      ...HALT,
      active: false,
      cleared_by: 'user:usr_x',
      cleared_at: '2026-04-02T20:00:00Z',
      clear_reason: 'checked',
    } as HaltView;
    const text = render('7', [ended]);
    expect(text).toMatch(/It ended: Ann, .* checked/);
  });

  it("says No access for a halt that is not among the reader's", () => {
    expect(render('8', [HALT])).toContain('No access');
  });
});
