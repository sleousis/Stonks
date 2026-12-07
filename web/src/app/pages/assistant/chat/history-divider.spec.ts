import { TestBed } from '@angular/core/testing';

import { COPY } from './copy';
import { HistoryDivider } from './history-divider';

describe('HistoryDivider', () => {
  it('CHAT-MEM-7: a visible divider says older messages are no longer sent', () => {
    const f = TestBed.createComponent(HistoryDivider);
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    expect(el.querySelector('[role="separator"]')?.textContent).toContain(COPY['C-MEM-2-plain']);
  });

  it('CHAT-A11Y-8: the summary opens through a disclosure button', () => {
    const f = TestBed.createComponent(HistoryDivider);
    f.componentRef.setInput('summary', 'You asked about AAPL.');
    f.detectChanges();
    const b = f.nativeElement.querySelector('button') as HTMLButtonElement;
    expect(b.getAttribute('aria-expanded')).toBe('false');
    b.click();
    f.detectChanges();
    expect(b.getAttribute('aria-expanded')).toBe('true');
    expect(f.nativeElement.querySelector('.summary')?.textContent).toContain('AAPL');
  });
});
