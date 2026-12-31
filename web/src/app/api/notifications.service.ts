import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { allItems, unwrap } from './api-call';
import {
  clearAlertEmail,
  clearNotifications,
  dismissNotificationSetup,
  getNotificationChannelHealth,
  getNotification,
  getNotificationDigest,
  getNotificationPreferences,
  listFailedNotifications,
  listNotificationDeliveries,
  listNotifications,
  markNotificationsRead,
  resendNotification,
  rotateWebhookSecret,
  sendTestNotification,
  setAlertEmail,
  setNotificationPrivacy,
  setNotificationDigest,
  setNotificationPause,
  setNotificationWebhook,
  setQuietHours,
  setStrategyMute,
  updateNotificationPreferences,
} from './generated/sdk/notifications.gen';
import { restorePushDevice } from './generated/sdk/push.gen';
import {
  createPushSubscription,
  deletePushDevice,
  deletePushSubscription,
  getPushSubscriptionStatus,
  getVapidKey,
  listPushSubscriptions,
} from './generated/sdk/push.gen';
import type {
  DigestUpdate,
  ListNotificationsData,
  PauseUpdate,
  PreferencesUpdate,
  PrivacyUpdate,
  PushSubscriptionRequest,
  QuietHoursUpdate,
} from './models';

/**
 * The signed-in user's notifications: Web Push devices, preferences, quiet
 * hours, their webhook (write-only) and the in-app feed.
 *
 * Push calls are silent (no error toast): the Settings panel that makes
 * them reports failures itself.
 */
@Injectable({ providedIn: 'root' })
export class NotificationsService {
  /** One of your notifications, for the page its link opened. */
  get(id: number) {
    return unwrap(getNotification({ path: { notification_id: id }, headers: SILENT_HEADERS }));
  }

  vapidKey() {
    return unwrap(getVapidKey({ headers: SILENT_HEADERS }));
  }

  subscribePush(body: PushSubscriptionRequest) {
    return unwrap(createPushSubscription({ body, headers: SILENT_HEADERS }));
  }

  /** Where this browser's subscription stands (REQ-NOTIF-PUSH-11). */
  pushStatus(endpoint: string) {
    return unwrap(getPushSubscriptionStatus({ body: { endpoint }, headers: SILENT_HEADERS }));
  }

  unsubscribePush(endpoint: string) {
    return unwrap(deletePushSubscription({ body: { endpoint }, headers: SILENT_HEADERS }));
  }

  pushDevices() {
    return allItems((query) => unwrap(listPushSubscriptions({ query })));
  }

  /** Remove another registered device by the id the device list shows. Silent. */
  async removePushDevice(id: string): Promise<void> {
    await unwrap(deletePushDevice({ path: { device_id: id }, headers: SILENT_HEADERS }));
  }

  /** Undo a removed device. */
  restorePushDevice(id: string) {
    return unwrap(restorePushDevice({ path: { device_id: id } }));
  }

  /** `silent` skips error toasts (the bell menu and the Inbox's setup card). */
  preferences(silent = false) {
    return unwrap(getNotificationPreferences({ headers: silent ? SILENT_HEADERS : undefined }));
  }

  updatePreferences(body: PreferencesUpdate) {
    return unwrap(updateNotificationPreferences({ body }));
  }

  setQuietHours(body: QuietHoursUpdate) {
    return unwrap(setQuietHours({ body }));
  }

  /** Hide money amounts in what push, Telegram, email and the webhook send. */
  setPrivacy(body: PrivacyUpdate) {
    return unwrap(setNotificationPrivacy({ body }));
  }

  /**
   * Null removes the webhook. The response shows its scheme and host only,
   * and the new signing secret this once (`webhook_signing_secret`).
   */
  setWebhook(url: string | null) {
    return unwrap(setNotificationWebhook({ body: { url } }));
  }

  /**
   * Alert emails to another address. It gets a confirmation link first and
   * no alert until it is opened (REQ-NOTIF-MAIL-8). The account address
   * takes effect at once.
   */
  setAlertEmail(address: string) {
    return unwrap(setAlertEmail({ body: { address } }));
  }

  /** Alert emails go to the account address again. */
  clearAlertEmail() {
    return unwrap(clearAlertEmail());
  }

  /** A new webhook signing secret, shown once. The old one stops working. */
  rotateWebhookSecret() {
    return unwrap(rotateWebhookSecret());
  }

  /** `silent` skips error toasts (the bell's background refresh). */
  feed(query?: ListNotificationsData['query'], silent = false) {
    return unwrap(listNotifications({ query, headers: silent ? SILENT_HEADERS : undefined }));
  }

  /**
   * Send the caller a test notification on every channel they turned on.
   * Silent: the caller words the answer (one test a minute, 429).
   */
  sendTest() {
    return unwrap(sendTestNotification({ headers: SILENT_HEADERS }));
  }

  /** Hide every notification in your feed (Stonks keeps its audit copy). */
  clearFeed() {
    return unwrap(clearNotifications());
  }

  /** Mark these ids read, or every notification when `ids` is omitted. */
  markRead(ids?: number[], silent = false) {
    return unwrap(
      markNotificationsRead({
        body: ids ? { ids } : {},
        headers: silent ? SILENT_HEADERS : undefined,
      }),
    );
  }

  /** How many alerts each category sent in 7 days, and which come once a day. */
  digest() {
    return unwrap(getNotificationDigest());
  }

  updateDigest(body: DigestUpdate) {
    return unwrap(setNotificationDigest({ body }));
  }

  /** Messages no retry could deliver, of the last 30 days. */
  failed() {
    return allItems((query) => unwrap(listFailedNotifications({ query })));
  }

  /** Every message to your channels of the last 30 days, with what became of it. */
  deliveries() {
    return allItems((query) => unwrap(listNotificationDeliveries({ query })));
  }

  /** Send one of them again. Silent: the caller words the answer (429 within a minute). */
  resend(id: number) {
    return unwrap(resendNotification({ path: { delivery_id: id }, headers: SILENT_HEADERS }));
  }

  /**
   * Pause every alert that is not high urgency (REQ-NOTIF-PREF-10). Null
   * resumes. The Inbox still gets each one.
   */
  setPause(pause: PauseUpdate['pause']) {
    return unwrap(setNotificationPause({ body: { pause } }));
  }

  /** Skip the first-time setup card for good (REQ-NOTIF-PREF-13). */
  dismissSetup() {
    return unwrap(dismissNotificationSetup());
  }

  /** Mute or unmute one strategy's alerts outside the Inbox (REQ-NOTIF-PREF-2). */
  setStrategyMute(strategyId: string, muted: boolean) {
    return unwrap(setStrategyMute({ path: { strategy_id: strategyId }, body: { muted } }));
  }

  /** Per channel, the last delivery that went and the last that failed (REQ-NOTIF-OPS-4). */
  channelHealth() {
    return unwrap(getNotificationChannelHealth());
  }
}
