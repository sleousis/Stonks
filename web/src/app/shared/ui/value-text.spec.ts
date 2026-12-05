import { TestBed } from '@angular/core/testing';

import { MISSING } from '../../core/format/format';
import { ValueText, isMissingText } from './value-text';

describe('ValueText', () => {
  function render(text: string | null | undefined, reason?: string) {
    const fixture = TestBed.createComponent(ValueText);
    fixture.componentRef.setInput('text', text);
    if (reason) fixture.componentRef.setInput('reason', reason);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('shows a value as it is', () => {
    const el = render('+1.20%');
    expect(el.textContent).toBe('+1.20%');
    expect(el.querySelector('.visually-hidden')).toBeNull();
  });

  it('shows the one empty mark, an en dash read out as Not available', () => {
    for (const empty of [null, undefined, '', MISSING, 'n/a']) {
      const el = render(empty);
      expect(el.querySelector('[aria-hidden="true"]')?.textContent).toBe('–');
      expect(el.querySelector('.visually-hidden')?.textContent).toBe('Not available');
    }
  });

  it('takes a reason for the screen reader', () => {
    const el = render(null, 'No stop set');
    expect(el.querySelector('.visually-hidden')?.textContent).toBe('No stop set');
  });

  it('knows an empty text', () => {
    expect(isMissingText(MISSING)).toBe(true);
    expect(isMissingText('0')).toBe(false);
  });
});
