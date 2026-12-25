import { TestBed } from '@angular/core/testing';
import { SwPush } from '@angular/service-worker';
import { BehaviorSubject } from 'rxjs';

import {
  DEVICE_INFO,
  type DeviceInfo,
  NOTIFICATION_API,
  type NotificationApi,
  NotificationPermissionService,
  PUSH_MOVE_KEY,
  subscriptionKey,
  unblockSteps,
} from './notification-permission.service';
import {
  PUSH_SUBSCRIPTION_API,
  type PushStanding,
  type PushSubscriptionApi,
} from './push-subscription-api';

class FakeNotification implements NotificationApi {
  permission: NotificationPermission = 'default';
  answer: NotificationPermission = 'granted';
  requestPermission = vi.fn(async () => {
    this.permission = this.answer;
    return this.answer;
  });
}

const SUB = {
  endpoint: 'https://push.example/abc',
  toJSON: () => ({ endpoint: 'https://push.example/abc', keys: { p256dh: 'p', auth: 'a' } }),
};

function fakeSwPush(enabled = true) {
  const subscription = new BehaviorSubject<unknown>(null);
  return {
    isEnabled: enabled,
    subscription,
    requestSubscription: vi.fn(async () => {
      subscription.next(SUB);
      return SUB;
    }),
    unsubscribe: vi.fn(async () => subscription.next(null)),
  };
}

function fakeServer(
  key: string | null,
  standing: PushStanding = { state: 'live', reason: null, resubscribe: false },
) {
  return {
    vapidPublicKey: vi.fn(async () => key),
    save: vi.fn(async () => undefined),
    remove: vi.fn(async () => undefined),
    status: vi.fn(async () => standing),
  };
}

/** base64url of raw bytes, as the server writes its VAPID key. */
function b64url(bytes: number[]): string {
  return btoa(String.fromCharCode(...bytes))
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/, '');
}

/** A browser subscription made with the key `bytes`. */
function subWithKey(endpoint: string, bytes: number[]) {
  return {
    endpoint,
    options: { applicationServerKey: new Uint8Array(bytes).buffer },
    toJSON: () => ({ endpoint, keys: { p256dh: 'p', auth: 'a' } }),
  };
}

interface Setup {
  notification?: FakeNotification | null;
  device?: Partial<DeviceInfo>;
  swPush?: ReturnType<typeof fakeSwPush> | null;
  server?: PushSubscriptionApi;
}

function setup(opts: Setup = {}) {
  const notification = opts.notification === undefined ? new FakeNotification() : opts.notification;
  const swPush = opts.swPush === undefined ? fakeSwPush() : opts.swPush;
  const server = opts.server ?? fakeServer('BPubKey');
  TestBed.configureTestingModule({
    providers: [
      { provide: NOTIFICATION_API, useValue: notification },
      {
        provide: DEVICE_INFO,
        useValue: { ios: false, standalone: false, userAgent: 'test', ...opts.device },
      },
      { provide: PUSH_SUBSCRIPTION_API, useValue: server },
      ...(swPush ? [{ provide: SwPush, useValue: swPush }] : []),
    ],
  });
  return { svc: TestBed.inject(NotificationPermissionService), notification, swPush, server };
}

describe('NotificationPermissionService', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => localStorage.clear());

  it('reports unsupported browsers', () => {
    const { svc } = setup({ notification: null });
    expect(svc.state()).toBe('unsupported');
  });

  it('asks iPhone users to install the app first, and never prompts there', async () => {
    const { svc, notification } = setup({ device: { ios: true, standalone: false } });
    expect(svc.state()).toBe('install-first');
    await svc.enable();
    expect(notification!.requestPermission).not.toHaveBeenCalled();
  });

  it('works on an iPhone once installed to the home screen', () => {
    const { svc } = setup({ device: { ios: true, standalone: true } });
    expect(svc.state()).toBe('default');
  });

  it('does not ask on its own; asks on enable and subscribes with the VAPID key', async () => {
    const { svc, notification, swPush, server } = setup();
    expect(notification!.requestPermission).not.toHaveBeenCalled();
    expect(svc.state()).toBe('default');

    await svc.enable();
    expect(notification!.requestPermission).toHaveBeenCalledOnce();
    expect(svc.state()).toBe('granted');
    expect(swPush!.requestSubscription).toHaveBeenCalledWith({ serverPublicKey: 'BPubKey' });
    expect(server.save).toHaveBeenCalledWith(
      { endpoint: 'https://push.example/abc', keys: { p256dh: 'p', auth: 'a' } },
      'test',
    );
    expect(svc.push()).toBe('on');
  });

  it('stops at permission while the server has no push support', async () => {
    const { svc, swPush } = setup({ server: fakeServer(null) });
    await svc.enable();
    expect(svc.state()).toBe('granted');
    expect(svc.push()).toBe('waiting-for-server');
    expect(swPush!.requestSubscription).not.toHaveBeenCalled();
  });

  it('says when the service worker is not running', async () => {
    const { svc } = setup({ swPush: fakeSwPush(false) });
    await svc.enable();
    expect(svc.push()).toBe('no-worker');
  });

  it('records a denial and does not subscribe', async () => {
    const notification = new FakeNotification();
    notification.answer = 'denied';
    const { svc, swPush } = setup({ notification });
    await svc.enable();
    expect(svc.state()).toBe('denied');
    expect(swPush!.requestSubscription).not.toHaveBeenCalled();
    expect(svc.push()).toBe('off');
  });

  it('unsubscribes and tells the server on disable', async () => {
    const { svc, swPush, server } = setup();
    await svc.enable();
    await svc.disable();
    expect(server.remove).toHaveBeenCalledWith('https://push.example/abc');
    expect(swPush!.unsubscribe).toHaveBeenCalledOnce();
    expect(svc.push()).toBe('off');
  });

  it('shows a readable error when subscribing fails', async () => {
    const swPush = fakeSwPush();
    swPush.requestSubscription.mockRejectedValueOnce(new Error('push service unreachable'));
    const { svc } = setup({ swPush });
    await svc.enable();
    expect(svc.error()).toContain('push service unreachable');
    expect(svc.busy()).toBe(false);
  });

  it('picks up an existing subscription on refresh', async () => {
    const notification = new FakeNotification();
    notification.permission = 'granted';
    const swPush = fakeSwPush();
    swPush.subscription.next(SUB);
    const { svc } = setup({ notification, swPush });
    await svc.refresh();
    expect(svc.push()).toBe('on');
  });

  it('offers a re-subscribe when the server turned this device off (REQ-NOTIF-PUSH-11)', async () => {
    const notification = new FakeNotification();
    notification.permission = 'granted';
    const swPush = fakeSwPush();
    swPush.subscription.next(SUB);
    const server = fakeServer('BPubKey', { state: 'revoked', reason: 'gone', resubscribe: true });
    const { svc } = setup({ notification, swPush, server });
    await svc.refresh();
    expect(server.status).toHaveBeenCalledWith('https://push.example/abc');
    expect(svc.revoked()).toBe(true);
    expect(svc.push()).toBe('off');

    // One tap: a fresh subscription, no permission prompt.
    server.status.mockResolvedValue({ state: 'live', reason: null, resubscribe: false });
    await svc.resubscribe();
    expect(notification.requestPermission).not.toHaveBeenCalled();
    expect(swPush!.unsubscribe).toHaveBeenCalledOnce();
    expect(swPush!.requestSubscription).toHaveBeenCalledWith({ serverPublicKey: 'BPubKey' });
    expect(server.save).toHaveBeenCalled();
    expect(svc.revoked()).toBe(false);
    expect(svc.push()).toBe('on');
  });

  it('offers nothing when the person turned this device off', async () => {
    const notification = new FakeNotification();
    notification.permission = 'granted';
    const swPush = fakeSwPush();
    swPush.subscription.next(SUB);
    const server = fakeServer('BPubKey', { state: 'revoked', reason: 'user', resubscribe: false });
    const { svc } = setup({ notification, swPush, server });
    await svc.refresh();
    expect(svc.revoked()).toBe(false);
    expect(svc.push()).toBe('off');
  });

  it('moves to a new server key without a prompt (REQ-NOTIF-PUSH-13)', async () => {
    const notification = new FakeNotification();
    notification.permission = 'granted';
    const swPush = fakeSwPush();
    const old = subWithKey('https://push.example/old', [1, 2, 3, 4]);
    swPush.subscription.next(old);
    const server = fakeServer(b64url([9, 9, 9, 9]));
    const { svc } = setup({ notification, swPush, server });
    await svc.refresh();
    expect(notification.requestPermission).not.toHaveBeenCalled();
    expect(swPush!.unsubscribe).toHaveBeenCalledOnce();
    expect(swPush!.requestSubscription).toHaveBeenCalledWith({
      serverPublicKey: b64url([9, 9, 9, 9]),
    });
    expect(server.save).toHaveBeenCalledWith(
      { endpoint: 'https://push.example/abc', keys: { p256dh: 'p', auth: 'a' } },
      'test',
      'https://push.example/old',
    );
    expect(svc.push()).toBe('on');
  });

  it('leaves the subscription of another person in this browser alone', async () => {
    const notification = new FakeNotification();
    notification.permission = 'granted';
    const swPush = fakeSwPush();
    swPush.subscription.next(subWithKey('https://push.example/theirs', [1, 2, 3, 4]));
    const server = fakeServer(b64url([9, 9, 9, 9]), {
      state: 'unknown',
      reason: null,
      resubscribe: false,
    });
    const { svc } = setup({ notification, swPush, server });
    await svc.refresh();
    expect(swPush!.unsubscribe).not.toHaveBeenCalled();
    expect(server.save).not.toHaveBeenCalled();
    expect(svc.push()).toBe('off');
    expect(svc.revoked()).toBe(false);
  });

  it('offers the one tap when a key move is cut off, and finishes it', async () => {
    const notification = new FakeNotification();
    notification.permission = 'granted';
    const swPush = fakeSwPush();
    swPush.subscription.next(subWithKey('https://push.example/old', [1, 2, 3, 4]));
    const server = fakeServer(b64url([9, 9, 9, 9]));
    server.save.mockRejectedValueOnce(new Error('offline'));
    const { svc } = setup({ notification, swPush, server });
    await svc.refresh();
    expect(svc.push()).toBe('off');
    expect(svc.revoked()).toBe(true);
    expect(localStorage.getItem(PUSH_MOVE_KEY)).toBe('https://push.example/old');

    await svc.resubscribe();
    expect(server.save).toHaveBeenLastCalledWith(
      { endpoint: 'https://push.example/abc', keys: { p256dh: 'p', auth: 'a' } },
      'test',
      'https://push.example/old',
    );
    expect(svc.push()).toBe('on');
    expect(svc.revoked()).toBe(false);
    expect(localStorage.getItem(PUSH_MOVE_KEY)).toBeNull();
  });

  it('goes on with a cut off key move at the next visit', async () => {
    localStorage.setItem(PUSH_MOVE_KEY, 'https://push.example/old');
    const notification = new FakeNotification();
    notification.permission = 'granted';
    const swPush = fakeSwPush(); // the browser dropped the old one and got no new one
    const server = fakeServer('BPubKey');
    const { svc } = setup({ notification, swPush, server });
    await svc.refresh();
    expect(server.status).toHaveBeenCalledWith('https://push.example/old');
    expect(notification.requestPermission).not.toHaveBeenCalled();
    expect(server.save).toHaveBeenCalledOnce();
    expect(svc.push()).toBe('on');
    expect(localStorage.getItem(PUSH_MOVE_KEY)).toBeNull();
  });

  it('leaves a subscription on the current key alone', async () => {
    const notification = new FakeNotification();
    notification.permission = 'granted';
    const swPush = fakeSwPush();
    swPush.subscription.next(subWithKey('https://push.example/same', [5, 6, 7]));
    const server = fakeServer(b64url([5, 6, 7]));
    const { svc } = setup({ notification, swPush, server });
    await svc.refresh();
    expect(swPush!.unsubscribe).not.toHaveBeenCalled();
    expect(swPush!.requestSubscription).not.toHaveBeenCalled();
    expect(svc.push()).toBe('on');
  });

  it('keeps the visit check quiet when the server cannot be asked', async () => {
    const notification = new FakeNotification();
    notification.permission = 'granted';
    const swPush = fakeSwPush();
    swPush.subscription.next(SUB);
    const server = fakeServer('BPubKey');
    server.status.mockRejectedValue(new Error('offline'));
    const { svc } = setup({ notification, swPush, server });
    await svc.refresh();
    expect(svc.push()).toBe('on');
    expect(svc.error()).toBeNull();
  });

  it('never asks again by itself once blocked (REQ-NOTIF-PUSH-12)', async () => {
    const notification = new FakeNotification();
    notification.permission = 'denied';
    const { svc } = setup({ notification });
    await svc.refresh();
    await svc.enable();
    expect(notification.requestPermission).not.toHaveBeenCalled();
    expect(svc.state()).toBe('denied');
  });

  it('reads the key a subscription was made with', () => {
    expect(subscriptionKey(subWithKey('x', [251, 255]))).toBe(b64url([251, 255]));
    expect(subscriptionKey({})).toBeNull();
  });
});

describe('unblockSteps', () => {
  const ua = {
    chrome:
      'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36',
    edge: 'Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 Edg/131.0',
    firefox: 'Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0',
    safari:
      'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15',
  };

  it('names the steps for each browser', () => {
    expect(unblockSteps(ua.chrome, false)).toContain('In Chrome');
    expect(unblockSteps(ua.edge, false)).toContain('In Edge');
    expect(unblockSteps(ua.firefox, false)).toContain('In Firefox');
    expect(unblockSteps(ua.safari, false)).toContain('In Safari');
    expect(unblockSteps(ua.safari, true)).toContain('iPhone');
    expect(unblockSteps('SomethingElse/1.0', false)).toContain('site settings');
  });
});
