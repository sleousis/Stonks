import { Component } from '@angular/core';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { NotificationFeedService } from './notification-feed.service';
import { OpenedNoticeService } from './opened-notice.service';

@Component({ template: '' })
class Blank {}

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
    req.flush({ detail: 'no' }, { status: 401, statusText: 'Unauthorized' });
    await tick();
    expect(router.url).toBe('/orders');
  });
});
