import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { PreferencesView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { DEVICE_INFO, NOTIFICATION_API } from '../../core/pwa/notification-permission.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { provideFakeCalendars } from '../../../testing/fake-calendars';
import { AlertSettingsPage } from './alert-settings.page';

const VIEW: PreferencesView = {
  channels: ['inapp', 'webpush', 'webhook'],
  preferences: [],
  quiet_start: null,
  quiet_end: null,
  timezone: 'UTC',
  webhook: null,
  event_alerts: [{ topic: 'earnings', label: 'Earnings coming up', enabled: true }],
};

const HEALTH = [
  {
    channel: 'email',
    last_sent_at: null,
    last_failed_at: new Date(Date.now() - 2 * 3_600_000).toISOString(),
    last_failed_reason: 'The service refused the message.',
  },
  {
    channel: 'webpush',
    last_sent_at: new Date(Date.now() - 5 * 60_000).toISOString(),
    last_failed_at: null,
    last_failed_reason: null,
  },
];
const SUBS = [
  { id: 'sub_1', strategy_id: 'momentum', strategy_name: 'Momentum', portfolio_id: 'pf_1' },
  { id: 'sub_2', strategy_id: 'momentum', strategy_name: 'Momentum', portfolio_id: 'pf_2' },
];

describe('AlertSettingsPage', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        provideFakeCalendars(),
        { provide: NOTIFICATION_API, useValue: null },
        { provide: DEVICE_INFO, useValue: { ios: false, standalone: false, userAgent: 'test' } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
  });

  afterEach(() => http.verify());

  /** Answer every read the page makes: two preference panels, devices, Telegram. */
  async function render(view: unknown = VIEW): Promise<HTMLElement> {
    const fixture = TestBed.createComponent(AlertSettingsPage);
    fixture.detectChanges();
    for (let i = 0; i < 30; i++) {
      await tick(1);
      for (const req of http.match((r) =>
        r.url.split('?')[0].endsWith('/api/notifications/preferences'),
      )) {
        req.flush(view as object);
      }
      for (const req of http.match((r) =>
        r.url.split('?')[0].endsWith('/api/push/subscriptions'),
      )) {
        req.flush(page([]));
      }
      for (const req of http.match((r) =>
        ['/api/notifications/failed', '/api/notifications/deliveries'].some((u) =>
          r.url.split('?')[0].endsWith(u),
        ),
      )) {
        req.flush(page([]));
      }
      for (const req of http.match((r) =>
        r.url.split('?')[0].endsWith('/api/notifications/digest'),
      )) {
        req.flush({ send_time: '18:00', timezone: 'UTC', categories: [] });
      }
      for (const req of http.match((r) =>
        r.url.split('?')[0].endsWith('/api/notifications/channels/health'),
      )) {
        req.flush(HEALTH);
      }
      for (const req of http.match((r) => r.url.split('?')[0].endsWith('/api/subscriptions'))) {
        req.flush(page(SUBS));
      }
      for (const req of http.match((r) => r.url.split('?')[0].endsWith('/api/telegram/link'))) {
        req.flush({ bot_configured: false, bot_enabled: false, linked: false });
      }
      for (const req of http.match((r) =>
        r.url.split('?')[0].endsWith('/api/assistant/briefings/prefs'),
      )) {
        req.flush({ available: false, pre_open: false, post_close: false });
      }
    }
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('puts every alert setting on one page, in two plain groups (F39)', async () => {
    const el = await render();
    const groups = [...el.querySelectorAll('h2')].map((h) => h.textContent?.trim());
    expect(groups).toEqual(['Where alerts reach you', 'What reaches you, and when']);
    const panels = [...el.querySelectorAll('h3')].map((h) => h.textContent?.trim());
    // Telegram first, and no Briefings while the install has them off (FR-16).
    expect(panels).toEqual([
      'Telegram',
      'Push on this device',
      'Your devices',
      'More channels',
      'Last deliveries',
      'Which alerts go where',
      'Upcoming events',
      'Quiet hours',
      'Strategies you follow',
      'Daily summary',
      'Price alerts',
    ]);
    expect(el.textContent).not.toMatch(/;/);
  });

  // REQ-NOTIF-PREF-16
  it('says first that alerts stay in the Inbox, and offers no control that cannot work', async () => {
    const el = await render({
      ...VIEW,
      outside_channels: ['webpush', 'email', 'telegram'].map((channel) => ({
        channel,
        available: false,
        needs: 'STONKS_SOMETHING',
      })),
    });
    const first = el.querySelector('.group')!.children[1];
    expect(first.textContent).toContain('Alerts show in your Inbox only');
    expect(el.textContent).not.toContain('STONKS_');
    const panels = [...el.querySelectorAll('h3')].map((h) => h.textContent?.trim());
    for (const gone of ['Telegram', 'Push on this device', 'Your devices']) {
      expect(panels).not.toContain(gone);
    }
    const buttons = [...el.querySelectorAll('button')].map((b) => b.textContent?.trim());
    expect(buttons).not.toContain('Turn on notifications');
    expect(buttons).not.toContain('Send a test notification');
  });

  it('says price alerts check daily closes and links to them', async () => {
    const el = await render();
    expect(el.textContent).toContain("each day's closing price");
    const link = el.querySelector<HTMLAnchorElement>('.btn[href="/notifications/price-alerts"]');
    expect(link?.textContent?.trim()).toBe('Open price alerts');
  });

  it('shows the three Notifications tabs', async () => {
    const el = await render();
    const tabs = [...el.querySelectorAll('.tabs a')].map((a) => a.textContent?.trim());
    expect(tabs).toEqual(['Inbox', 'Price alerts', 'Delivery']);
  });

  // REQ-NOTIF-OPS-4
  it('shows the last delivery and the last failure per channel in plain words', async () => {
    const el = await render();
    const rows = [...el.querySelectorAll('[data-testid=channel-health]')].map((li) =>
      li.textContent?.replace(/\s+/g, ' ').trim(),
    );
    expect(rows[0]).toContain('Email');
    expect(rows[0]).toContain('Nothing sent yet');
    expect(rows[0]).toContain('Last failed 2h ago: The service refused the message.');
    expect(rows[1]).toContain('Last sent 5m ago');
    expect(rows[1]).not.toContain('failed');
  });

  // REQ-NOTIF-PREF-2
  it('mutes a followed strategy from the alert settings, once per strategy', async () => {
    const el = await render();
    const switches = [...el.querySelectorAll<HTMLInputElement>('app-strategy-mutes input')];
    expect(switches.length).toBe(1);
    expect(switches[0].closest('label')?.textContent).toContain('Mute Momentum');
    switches[0].checked = true;
    switches[0].dispatchEvent(new Event('change'));
    const req = await nextRequest(http, '/api/notifications/strategies/momentum/mute', 'PUT');
    expect(req.request.body).toEqual({ muted: true });
    req.flush({
      ...VIEW,
      muted_strategies: [{ strategy_id: 'momentum', until: '9999-12-31T00:00:00Z' }],
    });
    await tick();
  });
});
