import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import type { MeView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { NOTIFICATION_POLL_MS } from '../../core/notify/notification-feed.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { NotificationBell, pausedLine } from './notification-bell';

describe('NotificationBell', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: NOTIFICATION_POLL_MS, useValue: 0 },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(unread: number, me: MeView | null = null) {
    if (me) {
      const loading = TestBed.inject(SessionService).load();
      (await nextRequest(http, '/api/auth/me')).flush(me);
      await loading;
    }
    const fixture = TestBed.createComponent(NotificationBell);
    fixture.detectChanges();
    (await nextRequest(http, '/api/notifications')).flush({ items: [], unread_count: unread });
    await tick();
    fixture.detectChanges();
    return { el: fixture.nativeElement as HTMLElement, fixture };
  }

  // REQ-NOTIF-FEED-13: the bell's accessible name carries the unread count.
  it('says how many are unread in its name', async () => {
    const { el } = await render(3);
    const bell = el.querySelector<HTMLButtonElement>('[data-bell-button]')!;
    expect(bell.tagName).toBe('BUTTON');
    expect(bell.getAttribute('aria-label')).toBe('Notifications, 3 unread');
    expect(bell.getAttribute('aria-expanded')).toBe('false');
    expect(el.querySelector('.badge')?.textContent?.trim()).toBe('3');
    expect(el.querySelector('.badge')?.getAttribute('aria-hidden')).toBe('true');
  });

  it('hides the badge when nothing is unread', async () => {
    const { el } = await render(0);
    expect(el.querySelector('[data-bell-button]')!.getAttribute('aria-label')).toBe(
      'Notifications',
    );
    expect(el.querySelector('.badge')).toBeNull();
  });

  it('caps the badge at 99+', async () => {
    const { el } = await render(250);
    expect(el.querySelector('.badge')?.textContent?.trim()).toBe('99+');
  });

  // REQ-NOTIF-FEED-8: a polite live region, always present, never focused.
  it('has a polite live region for urgent notifications', async () => {
    const { el } = await render(0);
    const live = el.querySelector('[data-bell-live]')!;
    expect(live.getAttribute('aria-live')).toBe('polite');
    expect(live.getAttribute('role')).toBe('status');
  });

  it('opens a menu with the Inbox and closes on Escape', async () => {
    const { el, fixture } = await render(2);
    const bell = el.querySelector<HTMLButtonElement>('[data-bell-button]')!;
    bell.click();
    fixture.detectChanges();
    expect(bell.getAttribute('aria-expanded')).toBe('true');
    const inbox = el.querySelector<HTMLAnchorElement>('#bell-menu a')!;
    expect(inbox.getAttribute('href')).toBe('/notifications');
    expect(inbox.textContent).toContain('2 unread');
    // Signed out: no pause, so no preferences read.
    expect(el.querySelector('.pause')).toBeNull();
    el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    fixture.detectChanges();
    expect(el.querySelector('#bell-menu')).toBeNull();
  });

  // REQ-NOTIF-PREF-10: pause in two taps (the bell, then a choice).
  it('pauses alerts in two taps and offers to resume', async () => {
    const { el, fixture } = await render(0, TRADER);
    el.querySelector<HTMLButtonElement>('[data-bell-button]')!.click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/notifications/preferences')).flush({ paused_until: null });
    await tick();
    fixture.detectChanges();
    const choices = [...el.querySelectorAll<HTMLButtonElement>('.pause button')];
    expect(choices.map((b) => b.textContent?.trim())).toEqual([
      'For 1 hour',
      'For 8 hours',
      "Until tomorrow's market open",
      'Until I resume',
    ]);
    choices[2].click();
    const put = await nextRequest(http, '/api/notifications/pause', 'PUT');
    expect(put.request.method).toBe('PUT');
    expect(put.request.body).toEqual({ pause: 'next_open' });
    put.flush({ paused_until: '2026-01-06T14:30:00Z' });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('#bell-menu')).toBeNull();

    el.querySelector<HTMLButtonElement>('[data-bell-button]')!.click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/notifications/preferences')).flush({
      paused_until: '9999-12-31T00:00:00Z',
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.paused')?.textContent).toContain('until you resume them');
    el.querySelector<HTMLButtonElement>('.pause button')!.click();
    const resume = await nextRequest(http, '/api/notifications/pause', 'PUT');
    expect(resume.request.body).toEqual({ pause: null });
    resume.flush({ paused_until: null });
    await tick();
  });

  it('words a pause end', () => {
    expect(pausedLine(null)).toBe('');
    expect(pausedLine('9999-12-31T00:00:00Z')).toBe('Alerts are paused until you resume them.');
    expect(pausedLine('2026-01-06T14:30:00Z')).toMatch(/^Alerts are paused until .+\.$/);
  });
});
