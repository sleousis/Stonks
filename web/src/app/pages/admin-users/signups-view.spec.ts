import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { UserView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { PendingSignups } from '../../shell/pending-signups';
import { nextRequest, page, tick } from '../../../testing/http';
import { SignupsView, signupOrder, signupState } from './signups-view';

const BASE: UserView = {
  id: 'u0',
  email: 'x@example.com',
  display_name: 'X',
  role: 'viewer',
  status: 'active',
  mfa_enrolled: false,
  created_at: '2026-12-01T10:00:00Z',
  last_login_at: null,
  origin: 'self',
  approval: 'approved',
  email_verified_at: '2026-12-01T10:05:00Z',
} as UserView;

const OLD = { ...BASE, id: 'u1', display_name: 'Old', created_at: '2026-11-01T10:00:00Z' };
const NEW = { ...BASE, id: 'u2', display_name: 'New', created_at: '2026-12-05T10:00:00Z' };
const WAITING = {
  ...BASE,
  id: 'u3',
  display_name: 'Wendy',
  email: 'wendy@example.com',
  approval: 'pending',
  created_at: '2026-10-01T10:00:00Z',
} as UserView;

describe('signupOrder and signupState', () => {
  it('puts accounts waiting for approval first, then the newest', () => {
    expect(signupOrder([OLD, NEW, WAITING]).map((u) => u.id)).toEqual(['u3', 'u2', 'u1']);
  });

  it('names where each account stands', () => {
    expect(signupState(WAITING).label).toBe('Waiting for approval');
    expect(signupState({ ...BASE, email_verified_at: null }).label).toBe('Email not confirmed');
    expect(signupState({ ...BASE, status: 'disabled' }).label).toBe('Disabled');
    expect(signupState(BASE).label).toBe('Active');
  });
});

describe('SignupsView', () => {
  let fixture: ComponentFixture<SignupsView>;
  let controller: HttpTestingController;
  let confirm: ReturnType<typeof vi.spyOn>;
  let withReason: ReturnType<typeof vi.spyOn>;
  let refresh: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    withReason = vi
      .spyOn(TestBed.inject(ConfirmService), 'confirmWithReason')
      .mockResolvedValue('asked by email');
    refresh = vi.spyOn(TestBed.inject(PendingSignups), 'refresh').mockResolvedValue();
  });

  afterEach(() => controller.verify());

  async function settle() {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  async function render(users: UserView[]) {
    fixture = TestBed.createComponent(SignupsView);
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/auth/users');
    expect(req.request.urlWithParams).toContain('origin=self');
    req.flush(page(users));
    await settle();
    return fixture.nativeElement as HTMLElement;
  }

  const buttonOf = (row: Element, text: string) =>
    [...row.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);

  it('says so when nobody signed up (D24)', async () => {
    const el = await render([]);
    expect(el.textContent).toContain('No new sign-ups. New accounts show here.');
  });

  it('lists waiting accounts first, with Approve only on those', async () => {
    const el = await render([NEW, WAITING]);
    const rows = [...el.querySelectorAll('.row')];
    expect(rows[0].textContent).toContain('Wendy');
    expect(rows[0].textContent).toContain('Waiting for approval');
    expect(buttonOf(rows[0], 'Approve')).toBeDefined();
    expect(buttonOf(rows[1], 'Approve')).toBeUndefined();
    expect(el.textContent).toContain('account waits');
    // Every action is at least 44px and names its person for screen readers.
    expect(buttonOf(rows[0], 'Approve')!.getAttribute('aria-label')).toBe('Approve Wendy');
  });

  it('names the country of the sign-up IP when the server knows it (REQ-ACCT-REG-14)', async () => {
    const el = await render([
      { ...NEW, signup_place: 'Internet', signup_country: 'GR' },
      { ...OLD, signup_place: 'Tailscale' },
    ]);
    const rows = [...el.querySelectorAll('.row')];
    expect(rows[0].textContent).toContain('Greece');
    expect(rows[0].textContent).toContain('(Internet)');
    expect(rows[1].textContent).toContain('Tailscale');
    expect(rows[1].textContent).not.toContain('Greece');
  });

  it('approves, then reloads the list and the nav count', async () => {
    const el = await render([WAITING]);
    buttonOf(el.querySelector('.row')!, 'Approve')!.click();
    const req = await nextRequest(controller, '/api/auth/users/u3/approve', 'POST');
    req.flush({ ...WAITING, approval: 'approved' });
    (await nextRequest(controller, '/api/auth/users')).flush(
      page([{ ...WAITING, approval: 'approved' }]),
    );
    await settle();
    expect(refresh).toHaveBeenCalled();
    expect(el.textContent).not.toContain('Waiting for approval');
  });

  it('deletes after a red confirm with a reason (REQ-BOOKS-SEC-4)', async () => {
    const el = await render([WAITING]);
    buttonOf(el.querySelector('.row')!, 'Delete')!.click();
    await tick();
    expect(withReason).toHaveBeenCalledWith(expect.objectContaining({ tone: 'danger' }));
    const req = await nextRequest(controller, '/api/auth/users/u3', 'DELETE');
    expect(req.request.urlWithParams).toContain('reason=asked');
    req.flush(null);
    (await nextRequest(controller, '/api/auth/users')).flush(page([]));
    await settle();
    expect(el.textContent).toContain('No new sign-ups.');
  });

  it('deletes a used account only once it is disabled, with the typed word (REQ-ACCT-ID-12)', async () => {
    const used = { ...NEW, last_login_at: '2026-12-05T11:00:00Z' };
    const el = await render([used]);
    expect(buttonOf(el.querySelector('.row')!, 'Delete')).toBeFalsy();
    fixture.destroy();
    const off = await render([{ ...used, status: 'disabled' as const }]);
    buttonOf(off.querySelector('.row')!, 'Delete')!.click();
    await tick();
    expect(withReason).toHaveBeenCalledWith(
      expect.objectContaining({ tone: 'danger', typedConfirmation: 'DELETE' }),
    );
    (await nextRequest(controller, '/api/auth/users/u2', 'DELETE')).flush(null);
    (await nextRequest(controller, '/api/auth/users')).flush(page([]));
    await settle();
  });

  it('disables only after the confirm', async () => {
    confirm.mockResolvedValueOnce(false);
    const el = await render([NEW]);
    buttonOf(el.querySelector('.row')!, 'Disable')!.click();
    await settle();
    controller.expectNone('/api/auth/users/u2');
  });

  it('says the account is gone when it was deleted meanwhile', async () => {
    const el = await render([WAITING]);
    buttonOf(el.querySelector('.row')!, 'Approve')!.click();
    (await nextRequest(controller, '/api/auth/users/u3/approve', 'POST')).flush(
      { title: 'Not Found', status: 404, detail: 'not_found: no such user' },
      { status: 404, statusText: 'Not Found' },
    );
    (await nextRequest(controller, '/api/auth/users')).flush(page([]));
    await settle();
    expect(el.textContent).toContain('This account no longer exists.');
  });
});
