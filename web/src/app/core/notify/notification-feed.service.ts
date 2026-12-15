import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, InjectionToken, inject, signal } from '@angular/core';

import type { FeedItemView } from '../../api/models';
import { NotificationsService } from '../../api/notifications.service';
import { t } from '../i18n/translate';
import { privateText } from '../privacy/amounts';

/** How often the bell re-reads the unread count while the tab is visible. 0 turns polling off. */
export const NOTIFICATION_POLL_MS = new InjectionToken<number>('NOTIFICATION_POLL_MS', {
  providedIn: 'root',
  factory: () => 60_000,
});

/** A deep link the router can open (same-app paths only), or null. */
export function appLink(link: string | null | undefined): string | null {
  return link && link.startsWith('/') && !link.startsWith('//') ? link : null;
}

/** How many of the newest rows each poll reads, to spot new urgent ones. */
export const NOTIFICATION_PEEK = 5;

/**
 * What the live region says about new urgent rows (REQ-NOTIF-FEED-8): the
 * title of one, or how many when several came at once. Empty for none.
 */
export function urgentAnnouncement(rows: readonly FeedItemView[]): string {
  if (rows.length === 0) return '';
  if (rows.length === 1) {
    return t('Urgent notification: {title}', { title: privateText(t(rows[0].title)) });
  }
  return t('New urgent notifications: {n}. Open the Inbox to read them.', { n: rows.length });
}

/**
 * The unread notification count, shared by the bell (top bar and sidebar)
 * and the notifications page. Polls quietly (no error toasts) while the tab
 * is visible, pauses while it is hidden, and refreshes on return and after
 * any mark-read. A poll that finds a new unread urgent row puts a line in
 * `announcement` for the bell's polite live region, without moving focus.
 */
@Injectable({ providedIn: 'root' })
export class NotificationFeedService {
  private readonly api = inject(NotificationsService);
  private readonly doc = inject(DOCUMENT);
  private readonly pollMs = inject(NOTIFICATION_POLL_MS);

  private readonly count = signal(0);
  private readonly lastOpened = signal<number | null>(null);
  private readonly said = signal('');
  /** The newest row id seen; null until the first read, which only sets it. */
  private newestSeen: number | null = null;
  private watchers = 0;
  /** Numbers each read; a count set after a read started wins over it. */
  private sequence = 0;
  private timer: ReturnType<typeof setInterval> | null = null;
  private readonly onVisibility = () => this.sync(true);

  /** Unread notifications from the last read. */
  readonly unread = this.count.asReadonly();
  /** The notification a link outside the console opened last. */
  readonly opened = this.lastOpened.asReadonly();
  /** The live region's line about new urgent notifications (REQ-NOTIF-FEED-8). */
  readonly announcement = this.said.asReadonly();

  /**
   * Keep the count fresh until `destroyRef` goes. Several watchers (two
   * bells) share one poll; it stops when the last one goes.
   */
  watch(destroyRef: DestroyRef): void {
    this.watchers += 1;
    if (this.watchers === 1) {
      this.doc.addEventListener('visibilitychange', this.onVisibility);
      this.sync(true);
    }
    destroyRef.onDestroy(() => {
      this.watchers -= 1;
      if (this.watchers > 0) return;
      this.doc.removeEventListener('visibilitychange', this.onVisibility);
      this.stopTimer();
    });
  }

  /** Re-read the unread count. A failed read keeps the last known count. */
  async refresh(): Promise<void> {
    const mine = ++this.sequence;
    try {
      const page = await this.api.feed({ limit: NOTIFICATION_PEEK }, true);
      this.notice(page.items);
      // A newer read or a mark-read since this one started knows better.
      if (mine === this.sequence) this.count.set(page.unread_count);
    } catch {
      // Offline or signed out: keep what we had, say nothing.
    }
  }

  /** The page read the feed or marked items read: take the server's count. */
  set(unread: number): void {
    this.sequence++;
    this.count.set(Math.max(0, unread));
  }

  /** Mark these ids read, or everything without ids. Updates the count from the reply. */
  async markRead(ids?: number[]) {
    const result = await this.api.markRead(ids);
    this.set(result.unread_count);
    return result;
  }

  /**
   * A push, an email or a Telegram link opened this notification: mark it
   * read. Quiet when it fails, since nobody asked for it on this page.
   */
  async markOpened(id: number): Promise<void> {
    try {
      const result = await this.api.markRead([id], true);
      this.set(result.unread_count);
      this.lastOpened.set(id);
    } catch {
      // Offline or signed out: the row stays unread.
    }
  }

  /** Announce unread urgent rows newer than the newest seen before. */
  private notice(items: readonly FeedItemView[]): void {
    const newest = items.reduce((max, n) => Math.max(max, n.id), 0);
    const before = this.newestSeen;
    this.newestSeen = Math.max(before ?? 0, newest);
    if (before === null) return; // the first read: nothing is new yet
    const fresh = items.filter((n) => n.id > before && n.urgent && !n.read_at);
    if (fresh.length) this.said.set(urgentAnnouncement(fresh));
  }

  private visible(): boolean {
    return this.doc.visibilityState !== 'hidden';
  }

  /** Start or stop the timer to match the tab's visibility. */
  private sync(readNow: boolean): void {
    if (!this.visible()) {
      this.stopTimer();
      return;
    }
    if (readNow) void this.refresh();
    if (this.timer || this.pollMs <= 0) return;
    this.timer = setInterval(() => void this.refresh(), this.pollMs);
  }

  private stopTimer(): void {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }
}
