import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { AccessRequestView, MeView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { TRADER, VIEWER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { ProfileAccess } from './profile-access';

const DAY = 86_400_000;
const at = (days: number) => new Date(Date.now() + days * DAY).toISOString();
const SENT: AccessRequestView = {
  status: 'sent',
  sent_at: at(-1),
  decided_at: null,
  reason: null,
  next_at: at(6),
};

describe('ProfileAccess (REQ-UX-ROLE-10)', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<ProfileAccess>;
  let el: HTMLElement;

  async function render(me: MeView) {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(me);
    await loading;
    fixture = TestBed.createComponent(ProfileAccess);
    fixture.detectChanges();
    el = fixture.nativeElement;
  }

  afterEach(() => http.verify());

  it('a viewer who never asked reads what a trader does, and asks', async () => {
    await render(VIEWER);
    expect(el.querySelector('.state')).toBeNull();
    el.querySelector('button')!.click();
    (await nextRequest(http, '/api/access-requests', 'POST')).flush(SENT);
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.state')!.getAttribute('data-status')).toBe('sent');
    expect(el.textContent).toContain('You can ask again from');
    expect(el.querySelector('button')).toBeNull();
  });

  it('a waiting request is read again, so an answer shows at once', async () => {
    await render({ ...VIEWER, access_request: SENT });
    (await nextRequest(http, '/api/auth/me')).flush({ ...VIEWER, access_request: SENT });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.state')!.textContent).toContain('Sent');
    // Coming back to the tab reads it again.
    window.dispatchEvent(new Event('focus'));
    (await nextRequest(http, '/api/auth/me')).flush({
      ...VIEWER,
      access_request: {
        ...SENT,
        status: 'declined',
        decided_at: at(0),
        reason: 'Read the risk notice first.',
      },
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.state')!.textContent).toContain('Declined');
    expect(el.querySelector('q')!.textContent).toBe('Read the risk notice first.');
  });

  it('a trader whose request was granted reads since when, with nothing to ask', async () => {
    await render({
      ...TRADER,
      access_request: { ...SENT, status: 'granted', decided_at: at(0) },
    });
    expect(el.querySelector('.state')!.textContent).toContain('Granted');
    expect(el.querySelector('button')).toBeNull();
  });
});
