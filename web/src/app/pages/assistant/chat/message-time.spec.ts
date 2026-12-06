import { TestBed } from '@angular/core/testing';

import { MessageTime, dayKey, fullDate, shortTime } from './message-time';

const AT = Date.UTC(2026, 11, 5, 13, 2);

describe('message time', () => {
  it('CHAT-MSG-7: shows the time in the user zone, Europe/Berlin by default', () => {
    expect(shortTime(AT)).toBe('14:02');
    expect(shortTime(AT, 'America/New_York')).toBe('08:02');
    expect(fullDate(AT)).toContain('2026');
    expect(dayKey(Date.UTC(2026, 11, 5, 23, 30))).toBe('2026-12-06');
  });

  it('CHAT-MSG-7: a bad zone falls back to Berlin instead of throwing', () => {
    expect(shortTime(AT, 'Not/AZone')).toBe('14:02');
  });

  it('CHAT-MSG-7: the full date shows on tap and is the accessible name', async () => {
    const f = TestBed.createComponent(MessageTime);
    f.componentRef.setInput('at', AT);
    f.detectChanges();
    const b = f.nativeElement.querySelector('button') as HTMLButtonElement;
    expect(b.textContent?.trim()).toBe('14:02');
    expect(b.getAttribute('aria-label')).toContain('Dec');
    b.click();
    f.detectChanges();
    expect(f.nativeElement.querySelector('.full')?.textContent).toContain('2026');
  });
});
