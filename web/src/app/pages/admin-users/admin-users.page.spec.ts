import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { AttentionView, UserView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { ADMIN } from '../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import { AdminUsersPage } from './admin-users.page';
import { auditTable } from '../../shared/ui/data-table/table-audit';

const ANN: UserView = {
  id: 'usr_1',
  email: 'ann@example.com',
  display_name: 'Ann',
  role: 'trader',
  status: 'active',
  mfa_enrolled: true,
  created_at: '2026-09-01T10:00:00Z',
  last_login_at: null,
};

const ME: UserView = { ...ANN, id: ADMIN.user_id, display_name: 'Boss', role: 'admin' };

describe('AdminUsersPage', () => {
  let fixture: ComponentFixture<AdminUsersPage>;
  let controller: HttpTestingController;
  let confirm: ReturnType<typeof vi.spyOn>;
  let ensure: ReturnType<typeof vi.fn>;

  beforeEach(async () => {
    ensure = vi.fn().mockResolvedValue(true);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: StepUpService, useValue: { ensure } },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(ADMIN);
    await loading;
  });

  afterEach(() => {
    // Who asks for trader access reads on its own; tested in access-requests.spec.ts.
    for (const req of controller.match((r) => r.url.split('?')[0] === '/api/access-requests')) {
      req.flush(page([]));
    }
    controller.verify();
  });

  async function render(users: UserView[] = [ANN, ME], attention: AttentionView[] = []) {
    fixture = TestBed.createComponent(AdminUsersPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/users')).flush(page(users));
    (await nextRequest(controller, '/api/people')).flush(page(attention));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  async function reload(users: UserView[], attention: AttentionView[] = []) {
    (await nextRequest(controller, '/api/auth/users')).flush(page(users));
    await tick();
    // Who needs attention is read again after a change that can alter it.
    for (const req of controller.match((r) => r.url.split('?')[0] === '/api/people')) {
      req.flush(page(attention));
    }
    await tick();
    fixture.detectChanges();
  }

  /** A person's row in the table (not the detail band under it). */
  function rowOf(el: HTMLElement, name: string) {
    return [...el.querySelectorAll('tbody tr')].find(
      (tr) => tr.querySelector('.who') && tr.textContent?.includes(name),
    )!;
  }

  /** Opens a person's detail, where the role and every change sit, and returns it. */
  function actionsOf(el: HTMLElement, name: string): HTMLElement {
    const toggle = rowOf(el, name).querySelector<HTMLButtonElement>(
      'button[aria-label^="Details for"]',
    )!;
    if (toggle.getAttribute('aria-expanded') !== 'true') {
      toggle.click();
      fixture.detectChanges();
    }
    return el.querySelector<HTMLElement>('.person-detail')!;
  }

  function button(root: Element, text: string) {
    return [...root.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!;
  }

  function type(el: HTMLElement, selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  it('flags locked codes and unused tokens in the Status column (MFA-10, TOK-9)', async () => {
    const el = await render([
      { ...ANN, stale_tokens: 2 },
      { ...ANN, id: 'usr_2', display_name: 'Cal', mfa_locked: true, stale_tokens: 1 },
      ME,
    ]);
    expect(rowOf(el, 'Ann').textContent).toContain('Unused token');
    expect(rowOf(el, 'Cal').textContent).toContain('Codes off');
    expect(rowOf(el, 'Boss').textContent).toContain('Active');
    expect(actionsOf(el, 'Ann').textContent).toContain('Tokens unused for 90 days');
  });

  /** Add person starts on the invite link; this picks a first password instead. */
  function pickPassword(el: HTMLElement) {
    el.querySelector<HTMLInputElement>('#add-user input[value="password"]')!.click();
    fixture.detectChanges();
  }

  it('invites a person by link, and shows it once without email (REQ-UX-HELP-8)', async () => {
    const el = await render();
    button(el, 'Add person').click();
    fixture.detectChanges();
    expect(el.querySelector('#user-password')).toBeNull();
    type(el, '#user-name', 'Ida');
    type(el, '#user-email', ' ida@example.com ');
    el.querySelector<HTMLFormElement>('#add-user form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(controller, '/api/auth/users/invite', 'POST');
    expect(req.request.body).toEqual({
      display_name: 'Ida',
      email: 'ida@example.com',
      role: 'trader',
    });
    const ida = { ...ANN, id: 'usr_4', display_name: 'Ida', mfa_enrolled: false, invited: true };
    req.flush({
      user: ida,
      emailed: false,
      link: '/password/invite#t=tok',
      expires_at: '2026-12-20T10:00:00Z',
    });
    await reload([ANN, ida, ME]);
    const sheet = el.querySelector('app-invite-link-sheet')!;
    expect(sheet.querySelector('code')?.textContent).toBe(
      `${window.location.origin}/password/invite#t=tok`,
    );
    expect(rowOf(el, 'Ida').textContent).toContain('Invited');

    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    button(actionsOf(el, 'Ida'), 'Send a new invite').click();
    (await nextRequest(controller, '/api/auth/users/usr_4/invite', 'POST')).flush({
      user: ida,
      emailed: true,
      link: null,
      expires_at: '2026-12-20T10:00:00Z',
    });
    await reload([ANN, ida, ME]);
    expect(success.mock.calls[0][0]).toBe('An invite is on its way to Ida.');
  });

  it('lists people by name and locks your own row', async () => {
    const el = await render();
    const names = [...el.querySelectorAll('.name')].map((n) => n.textContent?.trim());
    expect(names[0]).toContain('Ann');
    expect(names[1]).toContain('Boss');
    expect(el.textContent).toContain('Never signed in');
    expect(button(actionsOf(el, 'Boss'), 'Disable').disabled).toBe(true);
    expect(button(actionsOf(el, 'Ann'), 'Disable').disabled).toBe(false);
    // Resetting your own sign-in would end your session: Profile is the place for that.
    expect(button(actionsOf(el, 'Boss'), 'Reset authenticator app').disabled).toBe(true);
    expect(button(actionsOf(el, 'Boss'), 'Reset password').disabled).toBe(true);
    expect(button(actionsOf(el, 'Ann'), 'Reset password').disabled).toBe(false);
  });

  it('REQ-ACCT-UX-11: people load, fail with a retry, and say what to do when empty', async () => {
    fixture = TestBed.createComponent(AdminUsersPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const first = await nextRequest(controller, '/api/auth/users');
    expect(el.querySelector('app-loading-state')).not.toBeNull();

    first.flush({ title: 'x', status: 500 }, { status: 500, statusText: 'Server Error' });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('app-error-state')!.textContent).toContain('Could not load people');
    button(el.querySelector('app-error-state')!, 'Try again').click();
    fixture.detectChanges();
    await reload([]);
    expect(el.querySelector('app-error-state')).toBeNull();
    const empty = el.querySelector('app-empty-state')!;
    expect(empty.textContent).toContain('No people yet');
    expect(empty.textContent).toContain('Add a person to give them an account.');
  });

  it('shows when each person was last seen, with the full time for readers', async () => {
    const el = await render([{ ...ANN, last_login_at: '2026-12-01T09:30:00Z' }, ME]);
    const time = rowOf(el, 'Ann').querySelector('time')!;
    expect(time.getAttribute('datetime')).toBe('2026-12-01T09:30:00.000Z');
    expect(rowOf(el, 'Ann').querySelector('time + .visually-hidden')?.textContent).toContain(
      '2026-12-01',
    );
    expect(rowOf(el, 'Boss').textContent).toContain('Never signed in');
  });

  it('keeps the role and every change in the row detail, named for the person', async () => {
    const el = await render();
    expect(rowOf(el, 'Ann').querySelector('select')).toBeNull();
    const toggle = rowOf(el, 'Ann').querySelector('button[aria-label^="Details for"]')!;
    expect(toggle.getAttribute('aria-label')).toBe('Details for Ann');
    const detail = actionsOf(el, 'Ann');
    expect(detail.querySelector('label')?.textContent).toContain('Role for Ann');
    // The email sits under the name already: the detail does not repeat it.
    expect(detail.textContent).not.toContain('ann@example.com');
    expect(detail.textContent).toContain('Joined');
  });

  it('meets the table bar', async () => {
    const el = await render([
      ANN,
      { ...ME, last_login_at: '2026-12-06T08:00:00Z' },
      { ...ANN, id: 'usr_2', display_name: 'Cy', email: 'cy@example.com', role: 'viewer' },
    ]);
    expect(auditTable(el, { table: 'People with an account' })).toEqual([]);
  });

  it('says how to add the next person when the admin is alone', async () => {
    const el = await render([ME]);
    const note = el.querySelector('.first-run')!;
    expect(note.textContent).toContain('Only you so far.');
    expect(note.textContent).toContain('Use Add person');
    // Anyone may create an account (open sign-up): the note says where those show.
    expect(note.textContent).toContain('New sign-ups');
    expect(el.textContent).not.toContain('Ask your admin');
  });

  it('has two views, People and New sign-ups, the second from ?view=signups', async () => {
    fixture = TestBed.createComponent(AdminUsersPage);
    fixture.componentRef.setInput('view', 'signups');
    fixture.detectChanges();
    await tick();
    const both = controller.match((r) => r.url.split('?')[0] === '/api/auth/users');
    expect(both).toHaveLength(2);
    (await nextRequest(controller, '/api/people')).flush(page([]));
    for (const req of both) {
      req.flush(page(req.request.urlWithParams.includes('origin=self') ? [] : [ANN, ME]));
    }
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const tabs = [...el.querySelectorAll('[role="tab"]')];
    expect(tabs.map((t) => t.textContent?.trim())).toEqual(['Everyone', 'New sign-ups']);
    expect(tabs[1].getAttribute('aria-selected')).toBe('true');
    expect(el.querySelector('app-signups-view')).not.toBeNull();
    expect(el.querySelector('table')).toBeNull();
  });

  it('shows no first-run note once others have an account', async () => {
    const el = await render();
    expect(el.querySelector('.first-run')).toBeNull();
  });

  it('adds a person', async () => {
    const el = await render();
    button(el, 'Add person').click();
    fixture.detectChanges();
    pickPassword(el);
    // One line per role, each saying what it may do (AO-13, ux-ease flow 8); Trader first.
    const roles = [
      ...el.querySelectorAll<HTMLInputElement>(
        '#add-user input[type="radio"][formcontrolname="role"]',
      ),
    ];
    expect(roles.map((r) => r.closest('label')!.textContent!.replace(/\s+/g, ' ').trim())).toEqual([
      'Viewer: sees everything and runs paper portfolios. No real money.',
      'Trader: follows strategies and approves orders on their own portfolios.',
      'Admin: everything, including people and settings.',
      'Deputy: can stop all trading while you are away, and nothing else.',
    ]);
    expect(roles.find((r) => r.checked)?.value).toBe('trader');
    roles[0].click();
    fixture.detectChanges();
    expect(roles[0].checked).toBe(true);
    roles[1].click();
    fixture.detectChanges();
    type(el, '#user-name', 'Cal');
    type(el, '#user-email', ' cal@example.com ');
    type(el, '#user-password', 'a long first password');
    el.querySelector<HTMLFormElement>('#add-user form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(controller, '/api/auth/users', 'POST');
    expect(req.request.body).toEqual({
      display_name: 'Cal',
      email: 'cal@example.com',
      role: 'trader',
      password: 'a long first password',
    });
    req.flush({ ...ANN, id: 'usr_3', display_name: 'Cal', mfa_enrolled: false });
    await reload([ANN, ME]);
  });

  it('both password inputs are autocomplete=off with a reveal toggle (UX-40)', async () => {
    const el = await render();
    button(el, 'Add person').click();
    fixture.detectChanges();
    pickPassword(el);
    const first = el.querySelector<HTMLInputElement>('#user-password')!;
    expect(first.getAttribute('autocomplete')).toBe('off');
    expect(first.hasAttribute('data-1p-ignore')).toBe(true);
    expect(first.getAttribute('data-lpignore')).toBe('true');
    expect(first.type).toBe('password');
    button(first.parentElement!, 'Show').click();
    fixture.detectChanges();
    expect(first.type).toBe('text');

    button(actionsOf(el, 'Ann'), 'Reset password').click();
    fixture.detectChanges();
    const reset = el.querySelector<HTMLInputElement>('#reset-password')!;
    expect(reset.getAttribute('autocomplete')).toBe('off');
    expect(reset.hasAttribute('data-1p-ignore')).toBe(true);
    button(reset.parentElement!, 'Show').click();
    fixture.detectChanges();
    expect(reset.type).toBe('text');
  });

  it('generates a strong first password, shown and ready to copy (UX-40)', async () => {
    const el = await render();
    button(el, 'Add person').click();
    fixture.detectChanges();
    pickPassword(el);
    button(el, 'Generate').click();
    fixture.detectChanges();
    const input = el.querySelector<HTMLInputElement>('#user-password')!;
    expect(input.value).toMatch(/^([A-Za-z2-9]{5}-){3}[A-Za-z2-9]{5}$/);
    expect(input.type).toBe('text');
    expect(el.querySelector('#add-user app-copy-button')).not.toBeNull();
  });

  it('checks the form before sending', async () => {
    const el = await render();
    button(el, 'Add person').click();
    fixture.detectChanges();
    pickPassword(el);
    type(el, '#user-password', 'short');
    el.querySelector<HTMLFormElement>('#add-user form')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    expect(el.textContent).toContain('Enter a name.');
    expect(el.textContent).toContain('Use at least 12 characters.');
    controller.expectNone({ method: 'POST', url: '/api/auth/users' });
  });

  it('makes someone an admin only after a red confirm and a fresh code (F92)', async () => {
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    const el = await render();
    const select = actionsOf(el, 'Ann').querySelector<HTMLSelectElement>('select')!;
    select.value = 'admin';
    select.dispatchEvent(new Event('change'));
    const req = await nextRequest(controller, '/api/auth/users/usr_1', 'PATCH');
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Make Ann an admin?', tone: 'danger' }),
    );
    expect(ensure).toHaveBeenCalled();
    expect(req.request.body).toEqual({ role: 'admin' });
    req.flush({ ...ANN, role: 'admin' });
    await reload([{ ...ANN, role: 'admin' }, ME]);
    // The toast offers Undo, which puts the old role back.
    const action = success.mock.calls.at(-1)![2]!;
    expect(action.label).toBe('Undo');
    void action.run!();
    const undo = await nextRequest(controller, '/api/auth/users/usr_1', 'PATCH');
    expect(undo.request.body).toEqual({ role: 'trader' });
    undo.flush(ANN);
    await reload([ANN, ME]);
  });

  it('changes a lesser role with a plain confirm and no code', async () => {
    const el = await render();
    const select = actionsOf(el, 'Ann').querySelector<HTMLSelectElement>('select')!;
    select.value = 'viewer';
    select.dispatchEvent(new Event('change'));
    const req = await nextRequest(controller, '/api/auth/users/usr_1', 'PATCH');
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: 'default' }));
    expect(ensure).not.toHaveBeenCalled();
    req.flush({ ...ANN, role: 'viewer' });
    await reload([{ ...ANN, role: 'viewer' }, ME]);
  });

  it('keeps one Status column with pills only for exceptions (F134)', async () => {
    const el = await render([{ ...ANN, mfa_enrolled: false }, ME]);
    const heads = [...el.querySelectorAll('thead th')].map((t) => t.textContent?.trim());
    expect(heads).not.toContain('Authenticator');
    expect(rowOf(el, 'Ann').querySelector('app-status-pill')?.textContent).toContain(
      'No authenticator',
    );
    expect(rowOf(el, 'Boss').querySelector('app-status-pill')).toBeNull();
    expect(rowOf(el, 'Boss').textContent).toContain('Active');
  });

  it('puts the role back when the change is cancelled', async () => {
    confirm.mockResolvedValue(false);
    const el = await render();
    const select = actionsOf(el, 'Ann').querySelector<HTMLSelectElement>('select')!;
    select.value = 'viewer';
    select.dispatchEvent(new Event('change'));
    await tick();
    expect(select.value).toBe('trader');
    controller.expectNone('/api/auth/users/usr_1');
  });

  it('disables a person, saying what pauses', async () => {
    const el = await render();
    button(actionsOf(el, 'Ann'), 'Disable').click();
    const req = await nextRequest(controller, '/api/auth/users/usr_1', 'PATCH');
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        tone: 'danger',
        message: expect.stringContaining('(auto) pauses'),
      }),
    );
    expect(req.request.body).toEqual({ status: 'disabled' });
    req.flush({ ...ANN, status: 'disabled' });
    await reload([{ ...ANN, status: 'disabled' }, ME]);
    expect(button(actionsOf(el, 'Ann'), 'Enable')).toBeTruthy();
  });

  it('resets the authenticator', async () => {
    const el = await render();
    // The spoken name starts with the visible words (WCAG 2.5.3, FR-14).
    const reset = button(actionsOf(el, 'Ann'), 'Reset authenticator app');
    expect(reset.getAttribute('aria-label')).toMatch(/^Reset authenticator app for /);
    reset.click();
    (await nextRequest(controller, '/api/auth/users/usr_1/mfa', 'DELETE')).flush(null, {
      status: 204,
      statusText: 'No Content',
    });
    await reload([{ ...ANN, mfa_enrolled: false }, ME]);
    expect(rowOf(el, 'Ann').textContent).toContain('No authenticator');
  });

  it('resets a password with no typed email (F92)', async () => {
    const el = await render();
    button(actionsOf(el, 'Ann'), 'Reset password').click();
    fixture.detectChanges();
    const sheet = el.querySelector('#reset-password-form')!;
    expect(sheet.textContent).toContain('signed out');
    expect(sheet.textContent).toContain('API tokens stop working');
    const submit = button(sheet, 'Reset password');
    type(el, '#reset-password', 'short');
    fixture.detectChanges();
    expect(submit.disabled).toBe(true);
    expect(el.querySelector('#reset-typed')).toBeNull();
    type(el, '#reset-password', 'a brand new passphrase');
    fixture.detectChanges();
    expect(submit.disabled).toBe(false);
    submit.click();
    const req = await nextRequest(controller, '/api/auth/users/usr_1/password', 'POST');
    expect(req.request.body).toEqual({ new_password: 'a brand new passphrase' });
    req.flush(null, { status: 204, statusText: 'No Content' });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('#reset-password-form')).toBeNull();
  });

  it('marks a dormant person and shows their newest token use (REQ-ACCT-ID-13)', async () => {
    const el = await render([
      { ...ANN, dormant: true, last_token_used_at: '2026-01-02T10:00:00Z' },
      ME,
    ]);
    expect(rowOf(el, 'Ann').querySelector('app-status-pill')?.textContent).toContain('Dormant');
    const detail = actionsOf(el, 'Ann');
    expect(detail.textContent).toContain('Newest token use');
    expect(detail.textContent).toContain('No sign-in and no token use for 90 days');
  });

  it('changes a sign-in email in a sheet, and they are told (REQ-ACCT-ID-10)', async () => {
    const el = await render();
    const open = button(actionsOf(el, 'Ann'), 'Change email');
    expect(open.getAttribute('aria-label')).toMatch(/^Change email for /);
    open.click();
    fixture.detectChanges();
    const sheet = el.querySelector('#change-email-form')!;
    expect(sheet.textContent).toContain('told in their alerts');
    const submit = button(sheet, 'Change email');
    type(el, '#new-email', 'not an email');
    fixture.detectChanges();
    expect(submit.disabled).toBe(true);
    type(el, '#new-email', 'ann.new@example.com');
    fixture.detectChanges();
    expect(submit.disabled).toBe(false);
    submit.click();
    const req = await nextRequest(controller, '/api/auth/users/usr_1/email', 'PUT');
    expect(req.request.body).toEqual({ email: 'ann.new@example.com' });
    req.flush({ ...ANN, email: 'ann.new@example.com' });
    await reload([{ ...ANN, email: 'ann.new@example.com' }, ME]);
    expect(el.querySelector('#change-email-form')).toBeNull();
  });

  it('offers no real-money grant: that is each person alone (REQ-ACCT-REG-20)', async () => {
    const el = await render([ANN, ME]);
    expect(rowOf(el, 'Ann').textContent).not.toContain('Paper only');
    expect(actionsOf(el, 'Ann').textContent).not.toContain('real money');
  });

  it('is called People, and Close is a secondary button so the form has the one primary', async () => {
    const el = await render();
    expect(el.querySelector('h1')?.textContent?.trim()).toBe('People');
    button(el, 'Add person').click();
    fixture.detectChanges();
    const close = button(el, 'Close');
    expect(close.classList).not.toContain('btn-primary');
    const primaries = [...el.querySelectorAll('.btn-primary')].map((b) => b.textContent?.trim());
    // An invite link is the default way in (REQ-UX-HELP-8).
    expect(primaries).toEqual(['Invite person']);
  });

  it('opens the Add form from ?add=1', async () => {
    fixture = TestBed.createComponent(AdminUsersPage);
    fixture.componentRef.setInput('add', '1');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/users')).flush(page([ANN, ME]));
    (await nextRequest(controller, '/api/people')).flush(page([]));
    await tick();
    fixture.detectChanges();
    expect((fixture.nativeElement as HTMLElement).querySelector('#add-user')).not.toBeNull();
  });

  it('says who needs attention and links to their page (REQ-ACCT-PPL-1)', async () => {
    const el = await render(
      [ANN, { ...ANN, id: 'usr_2', display_name: 'Cy' }, ME],
      [
        { user_id: 'usr_1', problems: 2, blocked: true },
        { user_id: 'usr_2', problems: 1, blocked: false },
      ],
    );
    expect(rowOf(el, 'Ann').textContent).toContain('Cannot sign in');
    expect(rowOf(el, 'Cy').textContent).toContain('1 thing to fix');
    expect(rowOf(el, 'Boss').textContent).toContain('Nothing to fix');
    const links = [...rowOf(el, 'Ann').querySelectorAll('a')].map((a) => a.getAttribute('href'));
    expect(new Set(links)).toEqual(new Set(['/admin/users/usr_1']));
    expect(actionsOf(el, 'Ann').querySelector('a')?.textContent?.trim()).toBe('Open Ann');
  });

  it('still lists people when the checks cannot be read', async () => {
    fixture = TestBed.createComponent(AdminUsersPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/users')).flush(page([ANN, ME]));
    (await nextRequest(controller, '/api/people')).flush(
      { detail: 'no' },
      { status: 500, statusText: 'Error' },
    );
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(rowOf(el, 'Ann')).toBeTruthy();
    expect(el.textContent).not.toContain('Nothing to fix');
  });
});
