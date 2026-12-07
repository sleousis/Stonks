import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { CalendarSubscribe } from './calendar-subscribe';

describe('CalendarSubscribe', () => {
  let http: HttpTestingController;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await loading;
  });

  afterEach(() => http.verify());

  it('makes a feed URL, shows it once and links Google subscribe', async () => {
    const fixture = TestBed.createComponent(CalendarSubscribe);
    fixture.detectChanges();
    (await nextRequest(http, '/api/calendars/feed')).flush({ active: false });
    (await nextRequest(http, '/api/calendars/push')).flush([
      {
        provider: 'google',
        label: 'Google Calendar',
        available: false,
        unavailable_reason: 'Google Calendar is not set up on this server.',
        connected: false,
      },
    ]);
    await tick(5);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.textContent).toContain('not set up on this server');
    const make = [...el.querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent?.includes('Make a feed URL'),
    )!;
    make.click();
    (await nextRequest(http, '/api/calendars/feed', 'POST')).flush({
      path: '/api/calendar-feed/abc.ics',
      url: 'https://home.example/api/calendar-feed/abc.ics',
      created_at: '2026-12-06T10:00:00Z',
    });
    (await nextRequest(http, '/api/calendars/feed')).flush({ active: true });
    await tick(5);
    fixture.detectChanges();
    expect(el.querySelector('code')?.textContent).toBe(
      'https://home.example/api/calendar-feed/abc.ics',
    );
    const google = [...el.querySelectorAll<HTMLAnchorElement>('a')].find((a) =>
      a.textContent?.includes('Add to Google Calendar'),
    )!;
    expect(google.href).toContain('calendar.google.com/calendar/r?cid=webcal');
    expect(google.rel).toBe('noopener noreferrer');
  });
});
