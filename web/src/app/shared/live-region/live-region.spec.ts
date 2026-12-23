import { TestBed } from '@angular/core/testing';

import { LiveRegion, LiveRegionOutlet, newKeys } from './live-region';

describe('LiveRegion', () => {
  it('reads a halt at once and everything else politely (REQ-QUAL-A11Y-6)', async () => {
    const fixture = TestBed.createComponent(LiveRegionOutlet);
    const live = TestBed.inject(LiveRegion);
    live.say('2 new fills');
    live.say('Trading halted', 'assertive');
    fixture.detectChanges();
    await fixture.whenStable();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('[aria-live="polite"]')!.textContent!.trim()).toBe('2 new fills');
    expect(el.querySelector('[aria-live="assertive"]')!.textContent!.trim()).toBe('Trading halted');
    for (const region of el.querySelectorAll('[aria-live]')) {
      expect(region.getAttribute('aria-atomic')).toBe('true');
      expect(region.classList).toContain('visually-hidden');
    }
  });

  it('changes the text when the same words come twice, so they are read again', () => {
    const live = TestBed.inject(LiveRegion);
    live.say('1 new fill');
    const first = live.polite();
    live.say('1 new fill');
    expect(live.polite()).not.toBe(first);
    expect(live.polite().trim()).toBe('1 new fill');
  });

  it('says nothing for empty words', () => {
    const live = TestBed.inject(LiveRegion);
    live.say('   ');
    expect(live.polite()).toBe('');
  });
});

describe('newKeys', () => {
  it('treats the first reading as the baseline', () => {
    expect(newKeys(null, ['a', 'b'])).toEqual([]);
  });

  it('lists only what arrived since', () => {
    expect(newKeys(new Set(['a']), ['a', 'b', 'c'])).toEqual(['b', 'c']);
    expect(newKeys(new Set(['a', 'b']), ['b'])).toEqual([]);
  });
});
