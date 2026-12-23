import { Injectable, InjectionToken, computed, inject, signal } from '@angular/core';
import { SwPush } from '@angular/service-worker';
import { firstValueFrom } from 'rxjs';

import { msg, t } from '../i18n/translate';
import { readStored, removeStored, stringCodec, writeStored } from '../storage/stored';
import {
  PUSH_SUBSCRIPTION_API,
  type PushStanding,
  type PushSubscriptionData,
} from './push-subscription-api';

/** What still works after this browser refused (REQ-UX-PHONE-13). */
export const OTHER_WAYS = msg(
  'You can still get alerts by Telegram or email, if this Stonks has them set up. Both are in Alert settings.',
);

/** The slice of the browser's `Notification` global this service uses. */
export interface NotificationApi {
  readonly permission: NotificationPermission;
  requestPermission(): Promise<NotificationPermission>;
}

export const NOTIFICATION_API = new InjectionToken<NotificationApi | null>('NOTIFICATION_API', {
  providedIn: 'root',
  factory: () =>
    typeof globalThis.Notification === 'undefined'
      ? null
      : (globalThis.Notification as NotificationApi),
});

export interface DeviceInfo {
  /** iPhone or iPad (Safari delivers Web Push only to installed web apps there). */
  ios: boolean;
  /** Running as an installed app (home screen / standalone window). */
  standalone: boolean;
  userAgent: string;
}

export const DEVICE_INFO = new InjectionToken<DeviceInfo>('DEVICE_INFO', {
  providedIn: 'root',
  factory: () => {
    const nav = globalThis.navigator as (Navigator & { standalone?: boolean }) | undefined;
    const ua = nav?.userAgent ?? '';
    // iPadOS reports itself as a Mac with touch.
    const ios =
      /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && (nav?.maxTouchPoints ?? 0) > 1);
    const standalone =
      nav?.standalone === true ||
      (globalThis.matchMedia?.('(display-mode: standalone)').matches ?? false);
    return { ios, standalone, userAgent: ua };
  },
});

/**
 * - `unsupported`: this browser cannot show notifications.
 * - `install-first`: iPhone/iPad in Safari: add to the Home Screen first.
 * - `default`: not asked yet. `denied`: blocked in browser settings.
 * - `granted`: allowed.
 */
export type NotificationState = 'unsupported' | 'install-first' | NotificationPermission;

/**
 * - `off`: not subscribed. `on`: subscribed and registered with the server.
 * - `waiting-for-server`: allowed, but the server has no push support yet.
 * - `no-worker`: allowed, but the service worker is not running (dev server).
 */
export type PushStatus = 'off' | 'on' | 'waiting-for-server' | 'no-worker';

/**
 * The endpoint this browser gave up for a new one that the server has not
 * confirmed yet. The browser forgets a subscription it drops, so without
 * this a lost connection in between would end alerts here without a word.
 */
export const PUSH_MOVE_KEY = 'stonks.push.moving-from';

/** The slice of a browser `PushSubscription` the visit check reads. */
interface BrowserSubscription {
  endpoint: string;
  options?: { applicationServerKey?: ArrayBuffer | null };
  toJSON?: () => unknown;
}

/** The server key a browser subscription was made with, as base64url (null: not known). */
export function subscriptionKey(sub: {
  options?: { applicationServerKey?: ArrayBuffer | null };
}): string | null {
  const raw = sub.options?.applicationServerKey;
  if (!raw) return null;
  let text = '';
  for (const byte of new Uint8Array(raw)) text += String.fromCharCode(byte);
  return btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

/**
 * How to allow notifications again in this browser (REQ-NOTIF-PUSH-12).
 * A blocked site can only be unblocked by the person, in the browser's own
 * settings: the console never asks again by itself.
 */
export function unblockSteps(userAgent: string, ios: boolean): string {
  if (ios) {
    return t(
      'On iPhone or iPad, open the Settings app, then Notifications, then Stonks, and turn on Allow Notifications.',
    );
  }
  if (/Edg\//.test(userAgent)) {
    return t(
      'In Edge, select the lock left of the address, then Permissions for this site, and set Notifications to Allow. Then reload this page.',
    );
  }
  if (/Firefox\//.test(userAgent)) {
    return t(
      'In Firefox, select the lock left of the address, remove the block next to Send notifications, then reload this page.',
    );
  }
  if (/(Chrome|CriOS)\//.test(userAgent) && !/OPR\//.test(userAgent)) {
    return t(
      'In Chrome, select the icon left of the address, then Site settings, and set Notifications to Allow. Then reload this page.',
    );
  }
  if (/Safari\//.test(userAgent)) {
    return t(
      'In Safari, open Settings, then Websites, then Notifications, and set this site to Allow. Then reload this page.',
    );
  }
  return t(
    "Open your browser's site settings for this page, set Notifications to Allow, then reload this page.",
  );
}

/**
 * Notification permission and Web Push subscription for this browser.
 * Asks only when the trader presses the button in Settings (never on load),
 * then subscribes through Angular's service worker (SwPush) with the
 * server's VAPID key and hands the subscription to PUSH_SUBSCRIPTION_API.
 *
 * Each visit, `refresh()` checks this browser's subscription with the server
 * without a prompt:
 * - made with an older server key: it moves to the new key at once, if it is
 *   this person's own and still on (REQ-NOTIF-PUSH-13). A move that was cut
 *   off goes on at the next visit, and until then the one tap is offered;
 * - turned off by the server (gone, failures): `revoked` is set and the
 *   console offers one tap, `resubscribe()` (REQ-NOTIF-PUSH-11).
 * Once blocked, it never asks again: only the person can unblock
 * (REQ-NOTIF-PUSH-12, `unblockSteps`).
 */
@Injectable({ providedIn: 'root' })
export class NotificationPermissionService {
  private readonly api = inject(NOTIFICATION_API);
  private readonly device = inject(DEVICE_INFO);
  private readonly swPush = inject(SwPush, { optional: true });
  private readonly server = inject(PUSH_SUBSCRIPTION_API);

  private readonly permission = signal<NotificationPermission | null>(this.api?.permission ?? null);
  readonly push = signal<PushStatus>('off');
  readonly busy = signal(false);
  /** Last failure, in words for the Settings panel. */
  readonly error = signal<string | null>(null);
  /** The server turned this device off (gone or failures): offer one tap. */
  readonly revoked = signal(false);
  /** How to unblock notifications in this browser, for the `denied` state. */
  readonly unblockHint = computed(() => unblockSteps(this.device.userAgent, this.device.ios));
  private checking: Promise<void> | null = null;

  readonly state = computed<NotificationState>(() => {
    if (this.device.ios && !this.device.standalone) return 'install-first';
    return this.permission() ?? 'unsupported';
  });

  /**
   * Re-read the permission (the trader may have changed it in browser
   * settings), then check this browser's subscription with the server. Never
   * prompts, and a failed check leaves things as they were.
   */
  refresh(): Promise<void> {
    this.checking ??= this.check().finally(() => (this.checking = null));
    return this.checking;
  }

  private async check(): Promise<void> {
    this.permission.set(this.api?.permission ?? null);
    if (this.permission() !== 'granted' || !this.swPush?.isEnabled) return;
    const existing = (await firstValueFrom(this.swPush.subscription)) as BrowserSubscription | null;
    const cutOff = this.cutOffMove();
    if (existing) this.push.set('on');
    else if (cutOff === null) return;
    let moving = false;
    try {
      const key = await this.server.vapidPublicKey();
      if (!key) return;
      const used = existing ? subscriptionKey(existing) : null;
      if (existing && (used === null || used === key)) {
        const standing = await this.server.status(existing.endpoint);
        if (standing.state !== 'unknown') removeStored(PUSH_MOVE_KEY);
        if (standing.state !== 'unknown' || cutOff === null) {
          this.settle(standing);
          return;
        }
      }
      // A shared browser can hold another person's subscription, and one
      // that was turned off stays off: only a live one of their own moves.
      const from = cutOff ?? existing!.endpoint;
      const standing = await this.server.status(from);
      if (standing.state !== 'live') {
        this.settle(standing);
        return;
      }
      moving = true;
      await this.subscribe(key, from);
    } catch {
      // Offline or the server is busy: check again on the next visit. A move
      // that already dropped the old subscription offers the one tap now.
      if (moving && this.cutOffMove() !== null) {
        this.push.set('off');
        this.revoked.set(true);
      }
    }
  }

  private settle(standing: PushStanding): void {
    this.revoked.set(standing.resubscribe);
    if (standing.state !== 'live') this.push.set('off');
  }

  private cutOffMove(): string | null {
    return readStored(PUSH_MOVE_KEY, stringCodec, null);
  }

  /** One tap after the server turned this device off: a fresh subscription, no prompt. */
  async resubscribe(): Promise<void> {
    if (this.busy() || !this.swPush?.isEnabled) return;
    this.busy.set(true);
    this.error.set(null);
    try {
      const existing = (await firstValueFrom(
        this.swPush.subscription,
      )) as BrowserSubscription | null;
      const key = await this.server.vapidPublicKey();
      if (!key) {
        this.push.set('waiting-for-server');
        return;
      }
      await this.subscribe(key, this.cutOffMove() ?? existing?.endpoint);
    } catch (err) {
      this.error.set(
        t('Could not turn on notifications: {error}', {
          error: err instanceof Error ? err.message : String(err),
        }),
      );
    } finally {
      this.busy.set(false);
    }
  }

  /** Ask for permission (from a click), then subscribe to push. */
  async enable(): Promise<void> {
    if (!this.api || this.state() === 'install-first' || this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    try {
      const result =
        this.api.permission === 'default'
          ? await this.api.requestPermission()
          : this.api.permission;
      this.permission.set(result);
      if (result === 'granted') await this.subscribeNew();
    } catch (err) {
      this.error.set(
        t('Could not turn on notifications: {error}', {
          error: err instanceof Error ? err.message : String(err),
        }),
      );
    } finally {
      this.busy.set(false);
    }
  }

  /** Stop push to this browser (the permission itself stays with the browser). */
  async disable(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    try {
      if (this.swPush?.isEnabled) {
        const sub = await firstValueFrom(this.swPush.subscription);
        const cutOff = this.cutOffMove();
        if (cutOff !== null) await this.server.remove(cutOff);
        if (sub) {
          await this.server.remove(sub.endpoint);
          await this.swPush.unsubscribe();
        }
        removeStored(PUSH_MOVE_KEY);
      }
      this.revoked.set(false);
      this.push.set('off');
    } catch (err) {
      this.error.set(
        t('Could not turn off notifications: {error}', {
          error: err instanceof Error ? err.message : String(err),
        }),
      );
    } finally {
      this.busy.set(false);
    }
  }

  private async subscribeNew(): Promise<void> {
    if (!this.swPush?.isEnabled) {
      this.push.set('no-worker');
      return;
    }
    const key = await this.server.vapidPublicKey();
    if (!key) {
      this.push.set('waiting-for-server');
      return;
    }
    await this.subscribe(key, this.cutOffMove() ?? undefined);
  }

  /**
   * Subscribe with `key`. `replaces` is this browser's earlier endpoint: the
   * browser drops it first (it allows one subscription per key) and the
   * server retires it. It is remembered until the server has the new one.
   */
  private async subscribe(key: string, replaces?: string): Promise<void> {
    const swPush = this.swPush!;
    if (replaces !== undefined) writeStored(PUSH_MOVE_KEY, replaces, stringCodec);
    if (replaces !== undefined && (await firstValueFrom(swPush.subscription))) {
      await swPush.unsubscribe();
    }
    const sub = await swPush.requestSubscription({ serverPublicKey: key });
    const data = sub.toJSON() as PushSubscriptionData;
    if (replaces !== undefined && replaces !== data.endpoint) {
      await this.server.save(data, this.device.userAgent, replaces);
    } else {
      await this.server.save(data, this.device.userAgent);
    }
    removeStored(PUSH_MOVE_KEY);
    this.revoked.set(false);
    this.push.set('on');
  }
}
