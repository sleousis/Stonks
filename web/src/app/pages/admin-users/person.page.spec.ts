import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { PersonProblemView, PersonView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { ADMIN } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { PersonPage } from './person.page';

const PAT: PersonView = {
  id: 'usr_1',
  display_name: 'Pat',
  email: 'pat@example.com',
  role: 'trader',
  status: 'active',
  approval: null,
  origin: 'self',
  mfa_enrolled: true,
  created_at: '2026-09-01T10:00:00Z',
  last_login_at: '2026-12-01T09:30:00Z',
  deleted_at: null,
  problems: [],
  checks_failed: 0,
  sign_ins: [],
  failed_tries: 0,
  failed_jobs: [],
  channels: [],
  connections: [],
  window_days: 7,
};

const LOCKED: PersonProblemView = {
  code: 'sign_in_locked',
  level: 'blocked',
  text: 'They are locked out after too many failed sign-ins. It ends by itself in {minutes} min.',
  fix: 'Ask if it was them. If it was, unlock them. If not, reset their password.',
  values: { minutes: 12 },
  action: 'unlock',
};

const NOWHERE: PersonProblemView = {
  code: 'notifications_nowhere',
  level: 'note',
  text: 'No phone, browser or chat is set up, so their alerts show only inside Stonks.',
  fix: 'If they expect alerts on a phone, ask them to open Notifications and turn one on.',
  values: {},
  action: null,
};

describe('PersonPage', () => {
  let fixture: ComponentFixture<PersonPage>;
  let controller: HttpTestingController;
  let confirm: ReturnType<typeof vi.spyOn>;
  let success: ReturnType<typeof vi.spyOn>;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: StepUpService, useValue: { ensure: vi.fn().mockResolvedValue(true) } },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    success = vi.spyOn(TestBed.inject(ToastService), 'success');
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(ADMIN);
    await loading;
  });

  afterEach(() => controller.verify());

  async function answer(person: PersonView) {
    (await nextRequest(controller, `/api/people/${person.id}`)).flush(person);
    await tick();
    fixture.detectChanges();
  }

  async function render(over: Partial<PersonView> = {}) {
    const person = { ...PAT, ...over };
    fixture = TestBed.createComponent(PersonPage);
    fixture.componentRef.setInput('id', person.id);
    fixture.detectChanges();
    await answer(person);
    return fixture.nativeElement as HTMLElement;
  }

  function button(root: Element, text: string) {
    return [...root.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!;
  }

  it('opens with each problem as a sentence and its fix next to it (REQ-ACCT-PPL-3)', async () => {
    const el = await render({ problems: [LOCKED, NOWHERE] });
    expect(el.querySelector('h1')?.textContent?.trim()).toBe('Pat');
    const rows = [...el.querySelectorAll('.problems > li')];
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain('It ends by itself in 12 min.');
    expect(rows[0].textContent).toContain('Cannot sign in');
    expect(button(rows[0], 'Unlock')).toBeTruthy();
    expect(rows[1].textContent).toContain('Good to know');
    expect(rows[1].querySelector('button')).toBeNull();
    // A note is not something to fix.
    expect(el.querySelector('#health-title .count')?.textContent?.trim()).toBe('1');
  });

  it('says so when there is nothing to fix', async () => {
    const el = await render();
    expect(el.querySelector('#health-title')?.closest('section')?.textContent).toContain(
      'Nothing to fix',
    );
  });

  it('never says all is fine when a check could not run (REQ-ACCT-PPL-4)', async () => {
    const el = await render({ checks_failed: 1 });
    expect(el.textContent).toContain('Some checks could not run');
    expect(el.textContent).not.toContain('Nothing to fix');
  });

  it('unlocks from the problem and reads the person again (REQ-ACCT-PPL-9)', async () => {
    const el = await render({ problems: [LOCKED] });
    button(el, 'Unlock').click();
    const req = await nextRequest(controller, '/api/people/usr_1/unlock', 'POST');
    expect(confirm).toHaveBeenCalled();
    req.flush({ cleared: 5 });
    await tick();
    fixture.detectChanges();
    await answer(PAT);
    expect(success.mock.calls.at(-1)![0]).toBe('Pat can sign in again.');
    expect(el.querySelector('.problems')).toBeNull();
  });

  it('signs a person out everywhere only after a yes', async () => {
    confirm.mockResolvedValueOnce(false);
    const el = await render();
    button(el, 'Sign out everywhere').click();
    await tick();
    controller.expectNone('/api/people/usr_1/sign-out');
    button(el, 'Sign out everywhere').click();
    (await nextRequest(controller, '/api/people/usr_1/sign-out', 'POST')).flush({ signed_out: 2 });
    await tick();
    fixture.detectChanges();
    await answer(PAT);
    expect(success.mock.calls.at(-1)![0]).toBe('Pat is signed out everywhere.');
  });

  it('says when a test could reach no device (REQ-ACCT-PPL-10)', async () => {
    const el = await render();
    button(el, 'Send a test').click();
    (await nextRequest(controller, '/api/people/usr_1/test-notification', 'POST')).flush({
      deliveries: 0,
    });
    await tick();
    fixture.detectChanges();
    await answer(PAT);
    expect(success.mock.calls.at(-1)![0]).toContain('only inside Stonks');
  });

  it('shows sign-ins, jobs, channels and brokers in plain words', async () => {
    const el = await render({
      failed_tries: 3,
      sign_ins: [
        {
          device: 'Chrome on Windows',
          place: 'Home network',
          signed_in_at: '2026-12-01T09:30:00Z',
          last_seen_at: '2026-12-02T09:30:00Z',
          signed_in: false,
        },
      ],
      failed_jobs: [
        { id: 'job_1', kind: 'lab_run', failed_at: '2026-12-02T09:30:00Z', error: 'No prices.' },
      ],
      channels: [{ channel: 'webpush', targets: 2, failed: 1, last_sent_at: null }],
      connections: [{ broker: 'Alpaca', state: 'sign_in_expired', last_sync_at: null }],
    });
    for (const words of [
      'Failed tries in 7 days: 3',
      'Chrome on Windows',
      'Signed out',
      'No prices.',
      'Push',
      '2 devices or addresses',
      'Not delivered in 7 days: 1',
      'Alpaca',
      'Sign-in expired',
    ]) {
      expect(el.textContent).toContain(words);
    }
  });

  it('has no real-money button and no way to act as the person (REQ-ACCT-PPL-12)', async () => {
    const el = await render();
    const names = [...el.querySelectorAll('button')].map((b) => b.textContent?.trim());
    expect(names.join(' ')).not.toMatch(/real money|sign in as|view as/i);
  });

  it('locks the changes on your own page and points to Profile', async () => {
    const el = await render({ id: ADMIN.user_id, role: 'admin' });
    expect(button(el, 'Sign out everywhere')).toBeUndefined();
    expect(el.querySelector('a[href="/profile"]')).not.toBeNull();
  });

  it('shows only that a deleted account is gone', async () => {
    const el = await render({
      deleted_at: '2026-12-01T00:00:00Z',
      email: null,
      status: 'disabled',
      problems: [{ ...NOWHERE, code: 'account_deleted', text: 'This account was deleted.' }],
    });
    expect(el.textContent).toContain('This account was deleted.');
    expect(el.querySelector('#account-title')).toBeNull();
  });

  it('says it could not load an unknown person', async () => {
    fixture = TestBed.createComponent(PersonPage);
    fixture.componentRef.setInput('id', 'usr_x');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/people/usr_x')).flush(
      { detail: 'No such person.' },
      { status: 404, statusText: 'Not Found' },
    );
    await tick();
    fixture.detectChanges();
    expect((fixture.nativeElement as HTMLElement).querySelector('app-error-state')).not.toBeNull();
  });

  it('sends a new invite from the problem (REQ-UX-HELP-8)', async () => {
    const el = await render({
      mfa_enrolled: false,
      problems: [
        {
          code: 'invite_expired',
          level: 'blocked',
          text: 'Their invite link no longer works, so they cannot sign in.',
          fix: 'Send a new invite.',
          values: {},
          action: 'resend_invite',
        },
      ],
    });
    [...el.querySelectorAll('button')]
      .find((b) => b.textContent?.trim() === 'Send a new invite')!
      .click();
    (await nextRequest(controller, '/api/auth/users/usr_1/invite', 'POST')).flush({
      user: { ...PAT, invited: true },
      emailed: true,
      link: null,
      expires_at: '2026-12-20T10:00:00Z',
    });
    await tick();
    await answer(PAT);
    expect(success.mock.calls[0][0]).toBe('An invite is on its way to Pat.');
  });
});
