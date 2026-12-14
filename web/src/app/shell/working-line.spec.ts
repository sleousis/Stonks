import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ActionFeedbackService } from '../core/feedback/action-feedback.service';
import { WorkingLine } from './working-line';

describe('WorkingLine (REQ-UX-PERF-4)', () => {
  it('shows the bar while a page opens and names an action that takes long', () => {
    const opening = signal(false);
    const saying = signal<string | null>(null);
    TestBed.configureTestingModule({
      providers: [{ provide: ActionFeedbackService, useValue: { opening, saying } }],
    });
    const fixture = TestBed.createComponent(WorkingLine);
    const el = fixture.nativeElement as HTMLElement;
    fixture.detectChanges();
    expect(el.querySelector('.bar')).toBeNull();
    expect(el.querySelector('[role="status"]')!.textContent).toBe('');

    opening.set(true);
    saying.set('Save changes');
    fixture.detectChanges();
    expect(el.querySelector('.bar')).not.toBeNull();
    expect(el.querySelector('[role="status"]')!.textContent).toBe('Working on it: Save changes');
    expect(el.querySelector('.line')!.textContent).toBe('Working on it: Save changes');
  });
});
