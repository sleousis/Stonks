import { TestBed } from '@angular/core/testing';
import { SwPush } from '@angular/service-worker';
import { BehaviorSubject } from 'rxjs';

import {
  DEVICE_INFO,
  NOTIFICATION_API,
  NotificationPermissionService,
} from '../core/pwa/notification-permission.service';
import { PUSH_SUBSCRIPTION_API, type PushStanding } from '../core/pwa/push-subscription-api';
import { PushRevoked } from './push-revoked';

const SUB = {
  endpoint: 'https://push.example/abc',
  toJSON: () => ({ endpoint: 'https://push.example/abc', keys: { p256dh: 'p', auth: 'a' } }),
};

async function render(standing: PushStanding) {
  const subscription = new BehaviorSubject<unknown>(SUB);
  const swPush = {
    isEnabled: true,
    subscription,
    requestSubscription: vi.fn(async () => SUB),
    unsubscribe: vi.fn(async () => subscription.next(null)),
  };
  const server = {
    vapidPublicKey: vi.fn(async () => 'BKey'),
    save: vi.fn(async () => undefined),
    remove: vi.fn(async () => undefined),
    status: vi.fn(async () => standing),
  };
  const requestPermission = vi.fn();
  TestBed.configureTestingModule({
    providers: [
      { provide: NOTIFICATION_API, useValue: { permission: 'granted', requestPermission } },
      { provide: DEVICE_INFO, useValue: { ios: false, standalone: false, userAgent: 'test' } },
      { provide: PUSH_SUBSCRIPTION_API, useValue: server },
      { provide: SwPush, useValue: swPush },
    ],
  });
  const fixture = TestBed.createComponent(PushRevoked);
  fixture.detectChanges();
  // The visit check the component started on init.
  await TestBed.inject(NotificationPermissionService).refresh();
  fixture.detectChanges();
  return { fixture, el: fixture.nativeElement as HTMLElement, server, requestPermission };
}

describe('PushRevoked', () => {
  it('offers one tap when the server turned this device off', async () => {
    const { fixture, el, server, requestPermission } = await render({
      state: 'revoked',
      reason: 'failures',
      resubscribe: true,
    });
    expect(el.textContent).toContain('Notifications stopped reaching this device.');
    server.status.mockResolvedValue({ state: 'live', reason: null, resubscribe: false });
    el.querySelector('button')!.click();
    await vi.waitFor(() => expect(server.save).toHaveBeenCalled());
    fixture.detectChanges();
    expect(server.save).toHaveBeenCalled();
    expect(requestPermission).not.toHaveBeenCalled();
    expect(el.querySelector('[data-notice="push-revoked"]')).toBeNull();
  });

  it('stays quiet for a live device', async () => {
    const { el } = await render({ state: 'live', reason: null, resubscribe: false });
    expect(el.textContent?.trim()).toBe('');
  });
});
