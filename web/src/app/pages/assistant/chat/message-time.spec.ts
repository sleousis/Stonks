import { TestBed } from '@angular/core/testing';

import { activeFormat, browserFormat } from '../../../core/format/format';
import { MessageTime, dayKey, dayMonth, fullDate, shortTime } from './message-time';

const AT = Date.UTC(2026, 11, 5, 13, 2);

describe('message time', () => {
  beforeEach(() =>
    activeFormat.set({ locale: 'en-GB', timeZone: 'Europe/Berlin', dateStyle: 'iso' }),
  );
  afterEach(() => activeFormat.set(browserFormat()));

  it('CHAT-MSG-7: shows the time in the zone of the person when none is given', () => {
    expect(shortTime(AT)).toBe('14:02');
    expect(shortTime(AT, 'America/New_York')).toBe('08:02');
    expect(fullDate(AT)).toContain('2026');
    expect(dayKey(Date.UTC(2026, 11, 5, 23, 30))).toBe('2026-12-06');
  });

  it('CHAT-MSG-7: an unknown zone falls back to UTC instead of throwing', () => {
    expect(shortTime(AT, 'Not/AZone')).toBe('13:02');
  });

  it('CHAT-A11Y-12: dates follow the locale and zone on the account, times stay 24 hour', () => {
    expect(dayMonth(AT)).toBe('5 Dec');
    activeFormat.set({ locale: 'en-US', timeZone: 'America/New_York', dateStyle: 'iso' });
    expect(dayMonth(AT)).toBe('Dec 5');
    expect(shortTime(AT)).toBe('08:02');
    expect(fullDate(AT)).toMatch(/^Sat, Dec 5, 2026/);
    const f = TestBed.createComponent(MessageTime);
    f.componentRef.setInput('at', AT);
    f.detectChanges();
    expect(f.nativeElement.querySelector('button').getAttribute('aria-label')).toMatch(/Dec 5/);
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
