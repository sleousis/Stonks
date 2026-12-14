import { Injectable, inject } from '@angular/core';
import { NavigationEnd, Router } from '@angular/router';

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
 */
@Injectable({ providedIn: 'root' })
export class OpenedNoticeService {
  private readonly router = inject(Router);
  private readonly feed = inject(NotificationFeedService);

  /** Watch every navigation. Called once, when the app starts. */
  start(): void {
    this.router.events.subscribe((event) => {
      if (event instanceof NavigationEnd) this.opened(event.urlAfterRedirects);
    });
  }

  private opened(url: string): void {
    const tree = this.router.parseUrl(url);
    const value = tree.queryParams[NOTICE_PARAM];
    if (value === undefined) return;
    const id = Number(value);
    if (Number.isSafeInteger(id) && id > 0) void this.feed.markOpened(id);
    const rest = { ...tree.queryParams };
    delete rest[NOTICE_PARAM];
    tree.queryParams = rest;
    void this.router.navigateByUrl(tree, { replaceUrl: true });
  }
}
