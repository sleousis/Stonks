import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { DestroyRef } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import {
  NOTIFICATION_POLL_MS,
  NotificationFeedService,
  appLink,
  urgentAnnouncement,
} from './notification-feed.service';
import type { FeedItemView } from '../../api/models';

function row(id: number, extra: Partial<FeedItemView> = {}): FeedItemView {
  return {
    id,
    category: 'risk',
    level: 'warning',
    title: `Halt ${id}`,
    message: '',
    deep_link: null,
    created_at: '2026-01-05T15:00:00Z',
    read_at: null,
    urgent: false,
    ...extra,
  };
}
import { ToastService } from './toast.service';

const FEED = '/api/notifications';
const POLL_MS = 60_000;

/** Ends every watcher a test left open, so its poll never runs on into another test. */
const leftovers: (() => void)[] = [];

function fakeDestroyRef() {
  const callbacks: (() => void)[] = [];
  const ref = { onDestroy: (c: () => void) => callbacks.push(c) } as unknown as DestroyRef;
  const destroy = () => callbacks.splice(0).forEach((c) => c());
  leftovers.push(destroy);
  return { ref, destroy };
}

function setVisibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
  document.dispatchEvent(new Event('visibilitychange'));
}

describe('NotificationFeedService', () => {
  let http: HttpTestingController;
  let feed: NotificationFeedService;

  function setup(pollMs: number) {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: NOTIFICATION_POLL_MS, useValue: pollMs },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    feed = TestBed.inject(NotificationFeedService);
  }

  /** Let `ms` pass on the fake clock, with every promise on the way. */
  const pass = (ms = 0) => vi.advanceTimersByTimeAsync(ms);

  /** A read of the feed; `url` carries the query string. */
  const isFeed = (r: { url: string }) => r.url.split('?')[0] === FEED;

  /** The one feed read that is waiting. */
  async function read(ms = 0) {
    await pass(ms);
    return http.expectOne(isFeed);
  }

  beforeEach(() => {
    vi.useFakeTimers();
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => 'visible',
    });
  });

  afterEach(() => {
    leftovers.splice(0).forEach((end) => end());
    vi.useRealTimers();
  });

  it('reads the unread count quietly and polls while the tab is visible', async () => {
    setup(POLL_MS);
    const { ref, destroy } = fakeDestroyRef();
    feed.watch(ref);
    const first = await read();
    expect(first.request.urlWithParams).toContain('limit=5');
    first.flush({ items: [], unread_count: 3 });
    await pass();
    expect(feed.unread()).toBe(3);

    (await read(POLL_MS)).flush({ items: [], unread_count: 4 });
    await pass();
    expect(feed.unread()).toBe(4);
    destroy();
  });

  // REQ-NOTIF-FEED-8: a new urgent row is said in the bell's polite live region.
  it('announces a new unread urgent row, never the rows of the first read', async () => {
    setup(POLL_MS);
    const { ref, destroy } = fakeDestroyRef();
    feed.watch(ref);
    (await read()).flush({ items: [row(3, { urgent: true })], unread_count: 1 });
    await pass();
    expect(feed.announcement()).toBe('');

    (await read(POLL_MS)).flush({ items: [row(4), row(3, { urgent: true })], unread_count: 2 });
    await pass();
    expect(feed.announcement()).toBe('');

    (await read(POLL_MS)).flush({
      items: [row(6, { urgent: true, read_at: '2026-01-05T15:01:00Z' }), row(5, { urgent: true })],
      unread_count: 3,
    });
    await pass();
    expect(feed.announcement()).toBe('Urgent notification: Halt 5');
    destroy();
  });

  it('words several urgent rows as a count', () => {
    expect(urgentAnnouncement([])).toBe('');
    expect(urgentAnnouncement([row(1), row(2)])).toBe(
      'New urgent notifications: 2. Open the Inbox to read them.',
    );
  });

  it('pauses while the tab is hidden and reads again on return', async () => {
    setup(POLL_MS);
    const { ref, destroy } = fakeDestroyRef();
    feed.watch(ref);
    (await read()).flush({ items: [], unread_count: 1 });
    setVisibility('hidden');
    await pass(3 * POLL_MS);
    expect(http.match(isFeed).length).toBe(0);

    setVisibility('visible');
    (await read()).flush({ items: [], unread_count: 2 });
    await pass();
    expect(feed.unread()).toBe(2);
    destroy();
  });

  it('keeps the last count when a read fails, without a toast', async () => {
    setup(0);
    const { ref, destroy } = fakeDestroyRef();
    feed.watch(ref);
    (await read()).flush({ items: [], unread_count: 5 });
    await pass();
    const again = feed.refresh();
    (await read()).flush(null, { status: 500, statusText: 'Server Error' });
    await again;
    expect(feed.unread()).toBe(5);
    expect(TestBed.inject(ToastService).toasts()).toEqual([]);
    destroy();
  });

  it('shares one poll between watchers and stops when the last goes', async () => {
    setup(POLL_MS);
    const a = fakeDestroyRef();
    const b = fakeDestroyRef();
    feed.watch(a.ref);
    feed.watch(b.ref);
    (await read()).flush({ items: [], unread_count: 0 });
    a.destroy();
    (await read(POLL_MS)).flush({ items: [], unread_count: 0 });
    b.destroy();
    await pass(3 * POLL_MS);
    expect(http.match(isFeed).length).toBe(0);
  });

  it('takes the count from a mark-read reply', async () => {
    setup(0);
    const done = feed.markRead([7]);
    await pass();
    const req = http.expectOne({ url: '/api/notifications/read', method: 'POST' });
    expect(req.request.body).toEqual({ ids: [7] });
    req.flush({ updated: 1, unread_count: 2 });
    await done;
    expect(feed.unread()).toBe(2);
  });

  it('opens only same-app deep links', () => {
    expect(appLink('/orders')).toBe('/orders');
    expect(appLink('//evil.example')).toBeNull();
    expect(appLink('https://x.example')).toBeNull();
    expect(appLink(null)).toBeNull();
  });

  it('never lets a read that started before a mark-read bring the old count back', async () => {
    setup(0);
    void feed.refresh();
    const stale = await read();
    feed.set(0);
    stale.flush({ items: [], unread_count: 5 });
    await pass();
    expect(feed.unread()).toBe(0);
  });
});
