import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { activeFormat, browserFormat } from '../../core/format/format';
import { ZoneNote } from './zone-note';

describe('ZoneNote', () => {
  afterEach(() => activeFormat.set(browserFormat()));

  it('names the zone and leads to where it changes', () => {
    activeFormat.set({ locale: 'en-GB', timeZone: 'Asia/Tokyo', dateStyle: 'iso' });
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(ZoneNote);
    fixture.detectChanges();
    const link: HTMLAnchorElement = fixture.nativeElement.querySelector('a');
    expect(link.textContent?.trim()).toBe('Times are in Tokyo (GMT+9)');
    expect(link.getAttribute('href')).toBe('/profile#display');
    activeFormat.set({ locale: 'en-GB', timeZone: 'UTC', dateStyle: 'iso' });
    fixture.detectChanges();
    expect(link.textContent?.trim()).toBe('Times are in UTC');
  });
});
