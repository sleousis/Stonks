import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { FeedItemView, FeedView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { allowed as allowedFor, denial } from '../../core/auth/permissions';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import {
  NOTIFICATION_POLL_MS,
  NotificationFeedService,
} from '../../core/notify/notification-feed.service';
import { VIEWER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { componentCss, rulesFor } from '../../../testing/styles';
import { FEED_PAGE, NotificationFeed } from './notification-feed';
import { NotificationsPage, inboxStandfirst } from './notifications.page';

@Component({ template: '' })
class Blank {}

const minutesAgo = (m: number) => new Date(Date.now() - m * 60_000).toISOString();

const FILL: FeedItemView = {
  id: 12,
  category: 'order',
  level: 'info',
  title: 'Bought 10 AAPL.US',
  message: 'Filled at the open.',
  deep_link: '/orders',
  created_at: minutesAgo(5),
  read_at: null,
};
const RISK: FeedItemView = {
  id: 11,
  category: 'risk',
  level: 'warning',
  title: 'Drawdown at 8%',
  message: 'Buys are paused for this portfolio.',
  deep_link: null,
  created_at: minutesAgo(120),
  read_at: minutesAgo(60),
};
const FEED: FeedView = { items: [FILL, RISK], unread_count: 1 };

describe('NotificationsPage', () => {
  let fixture: ComponentFixture<NotificationsPage>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([
          { path: 'orders', component: Blank },
          { path: 'settings', component: Blank },
        ]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: NOTIFICATION_POLL_MS, useValue: 0 },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
  });

  afterEach(() => http.verify());

  async function render(feed: FeedView = FEED) {
    fixture = TestBed.createComponent(NotificationsPage);
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/notifications');
    req.flush(feed);
    await tick();
    fixture.detectChanges();
    return { el: fixture.nativeElement as HTMLElement, req };
  }

  async function settle() {
    await tick();
    fixture.detectChanges();
  }

  const items = (el: HTMLElement) => [...el.querySelectorAll<HTMLElement>('.feed li')];
  const button = (root: HTMLElement, text: string) =>
    [...root.querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent?.includes(text),
    );

  it('keeps a 44px touch target on Mark read and Open (old .text-btn and .open)', () => {
    const rules = rulesFor(componentCss(NotificationFeed), '.buttons .btn');
    expect(rules.length).toBe(2);
    expect(rules.every((r) => r.includes('var(--touch-min)'))).toBe(true);
  });

  it('builds the standfirst from the unread count', () => {
    expect(inboxStandfirst(3)).toBe(
      '3 unread, newest first. It all lands here, even when push is off.',
    );
    expect(inboxStandfirst(0)).toContain('You are all caught up.');
  });

  it('lists the feed newest first and marks unread items with an edge and a word', async () => {
    const { el, req } = await render();
    expect(req.request.urlWithParams).toContain('unread_only=false');
    expect(req.request.urlWithParams).toContain(`limit=${FEED_PAGE}`);
    const [first, second] = items(el);
    expect(first.classList).toContain('unread');
    expect(first.querySelector('.unread-tag')?.textContent?.trim()).toBe('Unread');
    expect(first.textContent).toContain('Order');
    expect(first.querySelector('app-category-glyph')?.getAttribute('data-category')).toBe('order');
    expect(el.querySelector('#feed-title')?.textContent).toContain('Inbox');
    expect(first.querySelector('time')?.textContent?.trim()).toBe('5m ago');
    expect(second.classList).not.toContain('unread');
    expect(second.querySelector('.unread-tag')).toBeNull();
    expect(second.textContent).toContain('Risk');
    expect(second.querySelector('app-status-pill')?.textContent?.trim()).toBe('Warning');
    expect(el.querySelector('#feed-title')?.textContent).toContain('1 unread');
    expect(TestBed.inject(NotificationFeedService).unread()).toBe(1);
  });

  it('stamps rows about a book PAPER or LIVE and leaves others bare (REQ-NOTIF-FEED-7)', async () => {
    const live: FeedItemView = { ...FILL, id: 13, portfolio_id: 'pf_live', live: true };
    const paper: FeedItemView = { ...RISK, portfolio_id: 'pf_1', live: false };
    const system: FeedItemView = { ...FILL, id: 10, category: 'system', live: null };
    const { el } = await render({ items: [live, paper, system], unread_count: 1 });
    const stamps = items(el).map((li) => li.querySelector('.meta app-mode-stamp')?.textContent);
    expect(stamps[0]).toContain('LIVE');
    expect(stamps[1]).toContain('PAPER');
    expect(stamps[2]).toBeUndefined();
  });

  it('marks all read with an empty body', async () => {
    const { el } = await render();
    button(el, 'Mark all read')!.click();
    const req = await nextRequest(http, '/api/notifications/read', 'POST');
    expect(req.request.body).toEqual({});
    req.flush({ updated: 1, unread_count: 0 });
    await settle();
    expect(el.querySelectorAll('.unread-tag').length).toBe(0);
    expect(TestBed.inject(NotificationFeedService).unread()).toBe(0);
    expect(button(el, 'Mark all read')!.disabled).toBe(true);
  });

  it('clears the feed after a confirm (REQ-NOTIF-DELIV-9)', async () => {
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    const { el } = await render();
    button(el, 'Clear feed')!.click();
    await tick();
    const req = await nextRequest(http, '/api/notifications/clear', 'POST');
    req.flush({ updated: 2, unread_count: 0 });
    await settle();
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ title: 'Clear your feed?' }));
    expect(items(el).length).toBe(0);
    expect(TestBed.inject(NotificationFeedService).unread()).toBe(0);
  });

  it('marks one item read by its id', async () => {
    const { el } = await render();
    button(items(el)[0], 'Mark read')!.click();
    const req = await nextRequest(http, '/api/notifications/read', 'POST');
    expect(req.request.body).toEqual({ ids: [12] });
    req.flush({ updated: 1, unread_count: 0 });
    await settle();
    expect(items(el)[0].classList).not.toContain('unread');
  });

  it('opens a deep link in the app and marks the item read', async () => {
    const { el } = await render();
    const open = items(el)[0].querySelector<HTMLAnchorElement>('a.open')!;
    expect(open.getAttribute('href')).toBe('/orders');
    expect(items(el)[1].querySelector('a.open')).toBeNull();
    open.click();
    const req = await nextRequest(http, '/api/notifications/read', 'POST');
    expect(req.request.body).toEqual({ ids: [12] });
    req.flush({ updated: 1, unread_count: 0 });
    await settle();
    expect(TestBed.inject(Router).url).toBe('/orders');
  });

  it('filters to unread only', async () => {
    const { el } = await render();
    button(el, 'Unread only')!.click();
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/notifications');
    expect(req.request.urlWithParams).toContain('unread_only=true');
    req.flush({ items: [], unread_count: 0 });
    await settle();
    expect(el.textContent).toContain('Nothing unread');
  });

  it('keeps Unread only in the address, so Back and a shared link return to it (REQ-UX-NAV-12)', async () => {
    const router = TestBed.inject(Router);
    await router.navigateByUrl('/?show=unread');
    fixture = TestBed.createComponent(NotificationsPage);
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/notifications');
    expect(req.request.urlWithParams).toContain('unread_only=true');
    req.flush({ items: [FILL], unread_count: 1 });
    await settle();
    button(fixture.nativeElement as HTMLElement, 'All')!.click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/notifications')).flush(FEED);
    await settle();
    expect(router.url).not.toContain('show=');
  });

  it('writes the filter into the address when it changes (REQ-UX-NAV-12)', async () => {
    const { el } = await render();
    button(el, 'Unread only')!.click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/notifications')).flush({ items: [], unread_count: 0 });
    await settle();
    expect(TestBed.inject(Router).url).toContain('show=unread');
  });

  it('explains what lands here when the feed is empty', async () => {
    const { el } = await render({ items: [], unread_count: 0 });
    expect(el.textContent).toContain('No notifications yet');
    // F112: when the first ones come, not a nudge to find strategies.
    expect(el.textContent).toContain('arrive after the next trading run');
    expect(el.textContent).not.toContain('Find strategies to follow');
    expect(el.textContent).toContain('fills, risk alerts');
    // Nothing to filter or mark yet: the inbox tools stay out of the way.
    expect(button(el, 'Mark all read')).toBeFalsy();
    expect(button(el, 'Unread only')).toBeFalsy();
  });

  it('pages to older items with before_id', async () => {
    const page = Array.from({ length: FEED_PAGE }, (_, i) => ({
      ...RISK,
      id: 100 - i,
      title: `Item ${100 - i}`,
    }));
    const { el } = await render({ items: page, unread_count: 0 });
    button(el, 'Show older')!.click();
    const req = await nextRequest(http, '/api/notifications');
    expect(req.request.urlWithParams).toContain(`before_id=${100 - FEED_PAGE + 1}`);
    req.flush({ items: [{ ...RISK, id: 5, title: 'Oldest' }], unread_count: 0 });
    await settle();
    expect(items(el).length).toBe(FEED_PAGE + 1);
    expect(el.textContent).toContain('Oldest');
    expect(button(el, 'Show older')).toBeUndefined();
  });

  it('drops an older page that arrives after the filter changed (UX-33)', async () => {
    const page = Array.from({ length: FEED_PAGE }, (_, i) => ({
      ...RISK,
      id: 100 - i,
      title: `Item ${100 - i}`,
    }));
    const { el } = await render({ items: page, unread_count: 0 });
    button(el, 'Show older')!.click();
    const older = await nextRequest(http, '/api/notifications');
    expect(older.request.urlWithParams).toContain('before_id=');

    button(el, 'Unread only')!.click();
    fixture.detectChanges();
    const unread = await nextRequest(http, '/api/notifications');
    expect(unread.request.urlWithParams).toContain('unread_only=true');
    unread.flush({ items: [{ ...RISK, id: 200, title: 'Fresh unread' }], unread_count: 1 });
    await settle();

    older.flush({ items: [{ ...RISK, id: 5, title: 'Stale older' }], unread_count: 0 });
    await settle();
    expect(el.textContent).toContain('Fresh unread');
    expect(el.textContent).not.toContain('Stale older');
    expect(items(el).length).toBe(1);
  });

  it('shows the filter as a radio group', async () => {
    const { el } = await render();
    const radios = [...el.querySelectorAll('[role=radiogroup] [role=radio]')];
    expect(radios.map((r) => r.textContent?.trim())).toEqual(['All', 'Unread only']);
    expect(radios[0].getAttribute('aria-checked')).toBe('true');
  });

  it('lets a viewer mark their own notifications read (REQ-NOTIF-FEED-5)', async () => {
    const session = TestBed.inject(SessionService);
    vi.mocked(session.can).mockImplementation((p) => allowedFor(VIEWER, p));
    vi.mocked(session.whyNot).mockImplementation((p) => denial(VIEWER, p));
    const { el } = await render();
    expect(el.querySelector('.permission-note')).toBeNull();
    button(items(el)[0], 'Mark read')!.click();
    const one = await nextRequest(http, '/api/notifications/read', 'POST');
    one.flush({ marked: 1, unread_count: 1 });
    await settle();
    expect(items(el)[0].classList).not.toContain('unread');
    button(el, 'Mark all read')!.click();
    (await nextRequest(http, '/api/notifications/read', 'POST')).flush({
      marked: 1,
      unread_count: 0,
    });
    await settle();
  });
});
