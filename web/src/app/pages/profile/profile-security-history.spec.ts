import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { SecurityEventView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import {
  HISTORY_PAGE,
  ProfileSecurityHistory,
  securityActionLabel,
  securityEventMeta,
} from './profile-security-history';

const SIGN_IN: SecurityEventView = {
  id: 9,
  created_at: '2026-12-06T10:00:00+00:00',
  action: 'auth.mfa.verify',
  by: 'you',
  place: 'Tailscale',
  ip: '100.70.1.2',
  details: '{}',
};
const EMAIL: SecurityEventView = {
  ...SIGN_IN,
  id: 8,
  action: 'user.email',
  by: 'an admin',
  place: '',
  ip: null,
};

/** A query value: the generated client puts the query in the URL itself. */
function query(req: TestRequest, key: string): string | null {
  return new URL(req.request.urlWithParams, 'http://x').searchParams.get(key);
}

function pageOf(items: SecurityEventView[], total = items.length, offset = 0) {
  return { items, total, limit: HISTORY_PAGE, offset };
}

describe('ProfileSecurityHistory (REQ-ACCT-AUD-4)', () => {
  let fixture: ComponentFixture<ProfileSecurityHistory>;
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function render(items: SecurityEventView[], total = items.length) {
    fixture = TestBed.createComponent(ProfileSecurityHistory);
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/audit/me');
    expect(query(req, 'limit')).toBe(String(HISTORY_PAGE));
    expect(query(req, 'offset')).toBe('0');
    req.flush(pageOf(items, total));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function button(el: HTMLElement, text: string) {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!;
  }

  it('lists your own events in plain words, newest first, with who and where', async () => {
    const el = await render([SIGN_IN, EMAIL]);
    const rows = el.querySelectorAll('li');
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain('Signed in with a code');
    expect(rows[0].textContent).toContain('By you · Tailscale · 100.70.1.2');
    expect(rows[1].textContent).toContain('Sign-in email changed');
    expect(rows[1].textContent).toMatch(/By an admin\s*$/);
  });

  it('pages back through older events', async () => {
    const el = await render([SIGN_IN], HISTORY_PAGE + 1);
    expect(button(el, 'Newer').disabled).toBe(true);
    button(el, 'Older').click();
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/audit/me');
    expect(query(req, 'offset')).toBe(String(HISTORY_PAGE));
    req.flush(pageOf([EMAIL], HISTORY_PAGE + 1, HISTORY_PAGE));
    await tick();
    fixture.detectChanges();
    expect(button(el, 'Older').disabled).toBe(true);
    expect(button(el, 'Newer').disabled).toBe(false);
  });

  it('says so when there is nothing yet', async () => {
    const el = await render([]);
    expect(el.textContent).toContain('Nothing yet');
  });

  it('never shows a recorded action as its code (REQ-ACCT-AUD-9)', () => {
    expect(securityActionLabel('user.timezone')).toBe('Time zone changed');
    expect(securityActionLabel('signup.email_sent')).toBe('Account email sent');
    expect(securityActionLabel('auth.something.new')).toBe('A change to your account');
    expect(securityEventMeta({ by: 'the system', place: 'Internet', ip: null })).toBe(
      'By the system · Internet',
    );
  });
});
