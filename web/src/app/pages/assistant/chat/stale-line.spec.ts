import { TestBed } from '@angular/core/testing';
import { activeFormat, browserFormat } from '../../../core/format/format';

import { StaleLine, isStale } from './stale-line';

const DAY = 86_400_000;
const NOW = Date.UTC(2026, 11, 7, 10, 0);

describe('stale line', () => {
  // A person whose display format is English (UK): "5 Dec" (CHAT-A11Y-12).
  beforeEach(() =>
    activeFormat.set({ locale: 'en-GB', timeZone: 'Europe/Berlin', dateStyle: 'iso' }),
  );
  afterEach(() => activeFormat.set(browserFormat()));

  it('CHAT-STATE-4: figures from an earlier day are stale', () => {
    expect(isStale(NOW - 2 * DAY, NOW, 'Europe/Berlin')).toBe(true);
    expect(isStale(NOW - 3600_000, NOW, 'Europe/Berlin')).toBe(false);
    expect(isStale(null, NOW, 'Europe/Berlin')).toBe(false);
  });

  it('CHAT-STATE-4: shows the date and Refresh figures', () => {
    const f = TestBed.createComponent(StaleLine);
    f.componentRef.setInput('lastDataAt', Date.UTC(2026, 11, 5, 16, 0));
    f.componentRef.setInput('now', NOW);
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    expect(el.textContent).toContain('5 Dec');
    const spy = vi.fn();
    f.componentInstance.refresh.subscribe(spy);
    (el.querySelector('button') as HTMLButtonElement).click();
    expect(spy).toHaveBeenCalled();
  });
});
