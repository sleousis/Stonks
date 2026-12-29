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
import { FEED_PAGE, NotificationFeed, kindCategories } from './notification-feed';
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

  const OUTSIDE = [
    { channel: 'webpush', available: true, needs: 'STONKS_VAPID_PUBLIC_KEY' },
    { channel: 'email', available: false, needs: 'STONKS_SMTP_HOST' },
    { channel: 'telegram', available: true, needs: 'STONKS_TELEGRAM_BOT_TOKEN' },
  ];

  async function render(feed: FeedView = FEED, prefs: object = { show_setup: false }) {
    fixture = TestBed.createComponent(NotificationsPage);
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/notifications');
    req.flush(feed);
    // The setup card reads the preferences of anyone who may set their own.
    if (TestBed.inject(SessionService).can('notifications.self')) {
      (await nextRequest(http, '/api/notifications/preferences')).flush(prefs);
    }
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
    // The setup card reads the preferences beside the feed.
    (await nextRequest(http, '/api/notifications/preferences')).flush({ show_setup: false });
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

  // REQ-NOTIF-FEED-6
  it('filters by kind, and orders take fills with them', async () => {
    const { el } = await render();
    const select = el.querySelector<HTMLSelectElement>('[data-testid=feed-kind]')!;
    expect([...select.options].map((o) => o.textContent?.trim())).toEqual([
      'All kinds',
      'Signals',
      'Orders and fills',
      'Risk alerts',
      'System',
      'Price alerts',
      'Upcoming events',
      'Screen alerts',
    ]);
    select.value = 'order';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/notifications');
    expect(req.request.urlWithParams).toContain('category=order');
    expect(req.request.urlWithParams).toContain('category=fill');
    req.flush({ items: [], unread_count: 1 });
    await settle();
    expect(el.textContent).toContain('None of this kind');
    button(el, 'Show all kinds')!.click();
    fixture.detectChanges();
    const all = await nextRequest(http, '/api/notifications');
    expect(all.request.urlWithParams).not.toContain('category=');
    all.flush(FEED);
    await settle();
  });

  it('maps each kind to its categories', () => {
    expect(kindCategories('all')).toBeUndefined();
    expect(kindCategories('system')).toEqual(['system', 'briefing', 'deploy']);
    expect(kindCategories('price')).toEqual(['price_alert']);
  });

  // REQ-NOTIF-FEED-13: a category is a word, never only a glyph or a colour,
  // and every action is a native button or link.
  it('names each category in words and keeps actions keyboard reachable', async () => {
    const { el } = await render();
    for (const li of items(el)) {
      expect(li.querySelector('app-category-glyph')?.getAttribute('aria-hidden')).toBe('true');
      expect(li.querySelector('.category')?.textContent?.trim()).toMatch(/^(Order|Risk)$/);
    }
    const actions = el.querySelectorAll('.feed .buttons > *');
    expect(actions.length).toBeGreaterThan(0);
    actions.forEach((a) => expect(['BUTTON', 'A']).toContain(a.tagName));
    // The unread state is a word too, not only the tint.
    expect(items(el)[0].querySelector('.unread-tag')?.textContent?.trim()).toBe('Unread');
  });

  // REQ-NOTIF-PREF-13
  it('shows the setup card with the channels this server has, and skips it for good', async () => {
    const { el } = await render(FEED, { show_setup: true, outside_channels: OUTSIDE });
    const card = el.querySelector<HTMLElement>('[data-testid=setup-card]')!;
    expect(card.textContent).toContain('Everything always lands here in your Inbox');
    const steps = [...card.querySelectorAll('a')].map((a) => a.textContent?.trim());
    expect(steps).toEqual(['Turn on push on this device', 'Link Telegram']);
    expect(card.querySelector('a')!.getAttribute('href')).toBe(
      '/notifications/settings#notify-title',
    );
    button(card, 'Skip for now')!.click();
    (await nextRequest(http, '/api/notifications/setup/dismiss', 'POST')).flush({
      show_setup: false,
    });
    await settle();
    expect(el.querySelector('[data-testid=setup-card]')).toBeNull();
  });

  it('shows no setup card once a channel is set', async () => {
    const { el } = await render(FEED, { show_setup: false, outside_channels: OUTSIDE });
    expect(el.querySelector('[data-testid=setup-card]')).toBeNull();
  });

  it('shows no setup card when the server has no outside channel', async () => {
    const none = OUTSIDE.map((c) => ({ ...c, available: false }));
    const { el } = await render(FEED, { show_setup: true, outside_channels: none });
    expect(el.querySelector('[data-testid=setup-card]')).toBeNull();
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
