import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { SessionView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { ProfileSessions, sessionWhere, signedOutText } from './profile-sessions';

const HERE: SessionView = {
  id: 's_here',
  created_at: '2026-12-01T10:00:00+00:00',
  last_seen_at: '2026-12-06T10:00:00+00:00',
  expires_at: '2026-12-31T10:00:00+00:00',
  ip: '127.0.0.1',
  device: 'Firefox on Windows',
  place: 'This computer',
  current: true,
};
const PHONE: SessionView = {
  ...HERE,
  id: 's_phone',
  ip: '100.70.1.2',
  device: 'Chrome on Android',
  place: 'Tailscale',
  current: false,
};

describe('ProfileSessions', () => {
  let fixture: ComponentFixture<ProfileSessions>;
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function render(sessions: SessionView[]) {
    fixture = TestBed.createComponent(ProfileSessions);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/sessions')).flush(page(sessions));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function button(el: HTMLElement, text: string) {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  }

  it('lists each device with where it came from and marks this one', async () => {
    const el = await render([HERE, PHONE]);
    const rows = el.querySelectorAll('.devices li');
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain('Firefox on Windows');
    expect(rows[0].textContent).toContain('This device');
    expect(rows[1].textContent).toContain('Tailscale');
    expect(rows[1].textContent).toContain('100.70.1.2');
    // This device has no Sign out of its own; the other row has one.
    expect(rows[0].querySelector('button')).toBeNull();
    expect(rows[1].querySelector('button')?.getAttribute('aria-label')).toBe(
      'Sign out Chrome on Android, Tailscale',
    );
  });

  it('hides Sign out everywhere else when only this device is signed in', async () => {
    const el = await render([HERE]);
    expect(button(el, 'Sign out everywhere else')).toBeUndefined();
  });

  it('signs out everywhere else after a confirm and says how many', async () => {
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    const el = await render([HERE, PHONE]);
    button(el, 'Sign out everywhere else')!.click();
    (await nextRequest(controller, '/api/auth/sessions/sign-out-others', 'POST')).flush({
      signed_out: 1,
    });
    (await nextRequest(controller, '/api/auth/sessions')).flush(page([HERE]));
    await tick();
    fixture.detectChanges();
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: 'danger' }));
    expect(el.querySelectorAll('.devices li').length).toBe(1);
  });

  it('signs out one device', async () => {
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    const el = await render([HERE, PHONE]);
    button(el, 'Sign out')!.click();
    (await nextRequest(controller, '/api/auth/sessions/s_phone', 'DELETE')).flush(null, {
      status: 204,
      statusText: 'No Content',
    });
    (await nextRequest(controller, '/api/auth/sessions')).flush(page([HERE]));
    await tick();
  });

  it('does nothing when the confirm is closed', async () => {
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(false);
    const el = await render([HERE, PHONE]);
    button(el, 'Sign out everywhere else')!.click();
    await tick();
    controller.expectNone('/api/auth/sessions/sign-out-others');
  });

  it('words the counts', () => {
    expect(signedOutText(0)).toBe('No other browser was signed in.');
    expect(signedOutText(1)).toBe('1 browser signed out.');
    expect(signedOutText(3)).toBe('3 browsers signed out.');
    expect(sessionWhere(PHONE)).toBe('Chrome on Android, Tailscale');
  });
});
