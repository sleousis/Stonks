import { Component } from '@angular/core';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { OpenedNotice } from '../../shell/opened-notice-strip';
import { NotificationFeedService } from './notification-feed.service';
import { OpenedNoticeService } from './opened-notice.service';

@Component({ template: '' })
class Blank {}

const NOTICE = {
  id: 42,
  category: 'risk',
  level: 'warning',
  title: 'Trading stopped for Growth',
  message: 'New orders are blocked.',
  deep_link: '/ops/halts?halt=7',
  created_at: '2026-04-01T22:00:00Z',
  read_at: null,
  portfolio_id: null,
  live: null,
};

describe('OpenedNoticeService', () => {
  let http: HttpTestingController;
  let router: Router;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([{ path: '**', component: Blank }]),
        ...provideApi(),
        provideHttpClientTesting(),
      ],
    });
    http = TestBed.inject(HttpTestingController);
    router = TestBed.inject(Router);
    TestBed.inject(OpenedNoticeService).start();
  });

  afterEach(() => http.verify());

  it('marks the opened notification read and cleans the address', async () => {
    await router.navigateByUrl('/orders?tab=open&notice=42#top');
    const req = await nextRequest(http, '/api/notifications/read', 'POST');
    expect(req.request.body).toEqual({ ids: [42] });
    (await nextRequest(http, '/api/notifications/42')).flush(NOTICE);
    req.flush({ updated: 1, unread_count: 3 });
    await tick();
    expect(TestBed.inject(NotificationFeedService).unread()).toBe(3);
    expect(TestBed.inject(NotificationFeedService).opened()).toBe(42);
    expect(router.url).toBe('/orders?tab=open#top');
  });

  it('ignores a value that is no id and an address without one', async () => {
    await router.navigateByUrl('/orders?notice=abc');
    await tick();
    expect(router.url).toBe('/orders');
    await router.navigateByUrl('/signals');
    await tick();
    http.expectNone('/api/notifications/read');
  });

  it('says nothing when the mark fails', async () => {
    await router.navigateByUrl('/orders?notice=42');
    const req = await nextRequest(http, '/api/notifications/read', 'POST');
    req.flush({ detail: 'no' }, { status: 500, statusText: 'Server Error' });
    (await nextRequest(http, '/api/notifications/42')).flush(
      { detail: 'notification not found' },
      { status: 404, statusText: 'Not Found' },
    );
    await tick();
    expect(router.url).toBe('/orders');
  });

  it('keeps the words of the notification on the page it opened, until another opens', async () => {
    const opened = TestBed.inject(OpenedNoticeService);
    await router.navigateByUrl('/ops/halts?halt=7&notice=42');
    (await nextRequest(http, '/api/notifications/read', 'POST')).flush({
      updated: 1,
      unread_count: 0,
    });
    (await nextRequest(http, '/api/notifications/42')).flush(NOTICE);
    await tick();
    expect(opened.notice()?.title).toBe('Trading stopped for Growth');
    const strip = TestBed.createComponent(OpenedNotice);
    strip.detectChanges();
    expect(strip.nativeElement.textContent).toContain('New orders are blocked.');
    // A filter on the same page keeps it, another page clears it.
    await router.navigateByUrl('/ops/halts?halt=7&tab=past');
    expect(opened.notice()).not.toBeNull();
    await router.navigateByUrl('/orders');
    expect(opened.notice()).toBeNull();
    strip.detectChanges();
    expect(strip.nativeElement.textContent.trim()).toBe('');
  });

  it('leaves an alert link to the callout on its page', async () => {
    await router.navigateByUrl('/charts/UP.US?alert=price.12&notice=42');
    (await nextRequest(http, '/api/notifications/read', 'POST')).flush({
      updated: 1,
      unread_count: 0,
    });
    await tick();
    http.expectNone('/api/notifications/42');
    expect(router.url).toBe('/charts/UP.US?alert=price.12');
  });
});
