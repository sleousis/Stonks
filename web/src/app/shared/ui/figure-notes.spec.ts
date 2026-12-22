import { TestBed } from '@angular/core/testing';

import { formatDate } from '../../core/format/format';
import { LeftOutNote, StaleNote, WriteError } from './figure-notes';

describe('figure notes', () => {
  it('marks a partial figure with the word, the count and the reason (REQ-BOOKS-ST-2)', () => {
    const fixture = TestBed.createComponent(LeftOutNote);
    fixture.componentRef.setInput('text', '3 sales are left out: no exchange rate converts them.');
    fixture.detectChanges();
    const note = (fixture.nativeElement as HTMLElement).querySelector('[role=note]')!;
    expect(note.querySelector('strong')?.textContent).toBe('Partial');
    expect(note.textContent).toContain('3 sales are left out');
  });

  it('says the day an old figure is as of (REQ-BOOKS-ST-3)', () => {
    const fixture = TestBed.createComponent(StaleNote);
    fixture.componentRef.setInput('day', '2026-12-04');
    fixture.componentRef.setInput('text', 'The exchange rate is more than a week old.');
    fixture.detectChanges();
    const note = (fixture.nativeElement as HTMLElement).querySelector('[role=status]')!;
    expect(note.querySelector('strong')?.textContent).toBe(`As of ${formatDate('2026-12-04')}`);
    expect(note.textContent).toContain('more than a week old');
  });

  it('shows a failed write only once there is one (REQ-BOOKS-ST-5)', () => {
    const fixture = TestBed.createComponent(WriteError);
    fixture.componentRef.setInput('message', null);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('p')).toBeNull();
    fixture.componentRef.setInput('message', 'No rate for CHF.');
    fixture.detectChanges();
    expect(el.querySelector('[role=alert]')?.textContent).toBe('No rate for CHF.');
  });
});
