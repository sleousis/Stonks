import { Injectable, inject, signal } from '@angular/core';
import { NavigationEnd, Router } from '@angular/router';

import type { FeedItemView } from '../../api/models';
import { NotificationsService } from '../../api/notifications.service';
import { NotificationFeedService } from './notification-feed.service';

/**
 * The query parameter a push, an email or a Telegram link carries: the feed
 * row it is about. Written by the server (`notify/events.py`, OPENED_PARAM).
 */
export const NOTICE_PARAM = 'notice';

/**
 * Marks a notification read when its link opens the console
 * (REQ-NOTIF-FEED-11), then takes the parameter off the address so a reload
 * or a shared link does not repeat it. The server only touches the signed-in
 * person's own rows, so someone else's id does nothing.
 *
 * What it said stays on the page it opened, word for word (REQ-UX-XAREA-2),
 * until it is closed or another page opens. A link to an alert (`?alert=`)
 * has its own callout on the page, so nothing is said twice.
 */
@Injectable({ providedIn: 'root' })
export class OpenedNoticeService {
  private readonly router = inject(Router);
  private readonly feed = inject(NotificationFeedService);
  private readonly api = inject(NotificationsService);

  private readonly current = signal<FeedItemView | null>(null);
  /** The notification that opened the page on screen. */
  readonly notice = this.current.asReadonly();
  /** The page it opened, without the query. */
  private path: string | null = null;

  /** Watch every navigation. Called once, when the app starts. */
  start(): void {
    this.router.events.subscribe((event) => {
      if (event instanceof NavigationEnd) this.opened(event.urlAfterRedirects);
    });
  }

  private opened(url: string): void {
    const tree = this.router.parseUrl(url);
    const path = url.split(/[?#]/)[0];
    if (path !== this.path) this.close();
    const value = tree.queryParams[NOTICE_PARAM];
    if (value === undefined) return;
    const id = Number(value);
    if (Number.isSafeInteger(id) && id > 0) {
      void this.feed.markOpened(id);
      if (tree.queryParams['alert'] === undefined) void this.show(id, path);
    }
    const rest = { ...tree.queryParams };
    delete rest[NOTICE_PARAM];
    tree.queryParams = rest;
    void this.router.navigateByUrl(tree, { replaceUrl: true });
  }

  /** Take the notification's words off the page. */
  close(): void {
    this.path = null;
    this.current.set(null);
  }

  private async show(id: number, path: string): Promise<void> {
    this.current.set(null);
    this.path = path;
    try {
      const notice = await this.api.get(id);
      // Another page opened while it loaded: its words do not belong there.
      if (this.path === path) this.current.set(notice);
    } catch {
      // Not this person's, or offline: the page itself still opened.
    }
  }
}
