import { TestBed } from '@angular/core/testing';

import {
  DEVICE_INFO,
  NOTIFICATION_API,
  type NotificationApi,
} from '../../core/pwa/notification-permission.service';
import { NotificationSettings } from './notification-settings';

function render(notification: NotificationApi | null, ios = false, userAgent = 'test') {
  TestBed.configureTestingModule({
    providers: [
      { provide: NOTIFICATION_API, useValue: notification },
      { provide: DEVICE_INFO, useValue: { ios, standalone: false, userAgent } },
    ],
  });
  const fixture = TestBed.createComponent(NotificationSettings);
  fixture.detectChanges();
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

describe('NotificationSettings', () => {
  it('offers a clear opt-in button and asks only when pressed', async () => {
    const notification = {
      permission: 'default' as NotificationPermission,
      requestPermission: vi.fn(async () => 'granted' as NotificationPermission),
    };
    const { fixture, el } = render(notification);
    expect(notification.requestPermission).not.toHaveBeenCalled();
    const button = [...el.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('Turn on notifications'),
    )!;
    button.click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(notification.requestPermission).toHaveBeenCalledOnce();
    // No service worker in tests: allowed, but delivery needs the installed console.
    expect(el.textContent).toContain('Allowed');
  });

  it('names email and Telegram as plain alternatives after a refusal (REQ-UX-PHONE-13)', async () => {
    const notification = {
      permission: 'default' as NotificationPermission,
      requestPermission: vi.fn(async () => 'denied' as NotificationPermission),
    };
    const { fixture, el } = render(notification);
    expect(el.textContent).not.toContain('Telegram or email');
    el.querySelector('button')!.click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(el.textContent).toContain('You can still get alerts by Telegram or email');
    // It never asks twice: the browser would not show the prompt again.
    expect(el.querySelector('button')).toBeNull();
    expect(notification.requestPermission).toHaveBeenCalledOnce();
  });

  it('explains Add to Home Screen on iPhone', () => {
    const { el } = render(
      { permission: 'default', requestPermission: vi.fn() } as unknown as NotificationApi,
      true,
    );
    expect(el.textContent).toContain('Add to Home Screen');
    expect(el.querySelector('button')).toBeNull();
  });

  it('explains how to unblock, for this browser, and never asks by itself', () => {
    const requestPermission = vi.fn();
    const firefox = 'Mozilla/5.0 (Windows NT 10.0; rv:133.0) Gecko/20100101 Firefox/133.0';
    const { el } = render(
      { permission: 'denied', requestPermission } as unknown as NotificationApi,
      false,
      firefox,
    );
    expect(el.textContent).toContain('blocked for this site');
    expect(el.textContent).toContain('In Firefox');
    // REQ-NOTIF-PUSH-12: no button that would prompt, and no prompt on load.
    expect(el.querySelector('button')).toBeNull();
    expect(requestPermission).not.toHaveBeenCalled();
  });

  it('says when the browser has no notifications', () => {
    const { el } = render(null);
    expect(el.textContent).toContain('cannot show notifications');
  });
});
