import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { problem } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { pasteIsBlocked } from '../../../testing/paste';
import { ForgotPasswordPage } from './forgot.page';
import { ResetPasswordPage } from './reset.page';

const CONFIG = {
  mode: 'open',
  email_available: true,
  captcha: { provider: 'none', site_key: null },
  versions: { terms: 1, privacy: 1, risk: 1 },
  password: { min: 12, max: 256 },
};

describe('password reset pages (5.9, REQ-ACCT-SIGNUP-23)', () => {
  let controller: HttpTestingController;

  function setup(fragment: string | null = null, data: Record<string, unknown> = {}) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ActivatedRoute, useValue: { snapshot: { fragment, data } } },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
  }

  afterEach(() => controller.verify());

  function type(el: HTMLElement, selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  it('forgot: always the same answer, whatever the address', async () => {
    setup();
    const fixture = TestBed.createComponent(ForgotPasswordPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/signup')).flush(CONFIG);
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    type(el, '#forgot-email', 'who@example.com');
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(controller, '/api/auth/password/forgot', 'POST');
    expect(req.request.body).toEqual({ email: 'who@example.com' });
    req.flush(null, { status: 202, statusText: 'Accepted' });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain(
      'If that email has an account, we sent a link. It works for 30 minutes.',
    );
  });

  it('forgot: without email, says to ask an admin and has no form (D18)', async () => {
    setup();
    const fixture = TestBed.createComponent(ForgotPasswordPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/signup')).flush({
      ...CONFIG,
      email_available: false,
    });
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('form')).toBeNull();
    expect(el.textContent).toContain(
      "This server can't send email. Ask an admin to reset your password.",
    );
  });

  it('reset: sets the password from the fragment token, then offers sign-in', async () => {
    setup('t=rst');
    const fixture = TestBed.createComponent(ResetPasswordPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('h1')?.textContent?.trim()).toBe('Choose a new password');
    type(el, '#reset-new', 'a brand new long sentence');
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(controller, '/api/auth/password/reset', 'POST');
    expect(req.request.body).toEqual({ token: 'rst', password: 'a brand new long sentence' });
    req.flush(null, { status: 204, statusText: 'No Content' });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Password changed. Sign in with your new password.');
  });

  it('works with password managers and paste (REQ-QUAL-A11Y-7)', async () => {
    setup('t=rst');
    const forgot = TestBed.createComponent(ForgotPasswordPage);
    forgot.detectChanges();
    (await nextRequest(controller, '/api/auth/signup')).flush(CONFIG);
    await tick();
    forgot.detectChanges();
    const first = forgot.nativeElement as HTMLElement;
    expect(first.querySelector('#forgot-email')!.getAttribute('autocomplete')).toBe('username');
    expect(pasteIsBlocked(first)).toEqual([]);

    const reset = TestBed.createComponent(ResetPasswordPage);
    reset.detectChanges();
    const el = reset.nativeElement as HTMLElement;
    expect(el.querySelector('#reset-new')!.getAttribute('autocomplete')).toBe('new-password');
    expect(pasteIsBlocked(el)).toEqual([]);
  });

  it('reset: a used link says so', async () => {
    setup('t=rst');
    const fixture = TestBed.createComponent(ResetPasswordPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    type(el, '#reset-new', 'a brand new long sentence');
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    (await nextRequest(controller, '/api/auth/password/reset', 'POST')).flush(
      problem(400, 'link_used: x'),
      { status: 400, statusText: 'Bad Request' },
    );
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('This link was already used.');
  });

  it('reset: an account with a second factor also asks for a code (REQ-ACCT-REG-8)', async () => {
    setup('t=rst');
    const fixture = TestBed.createComponent(ResetPasswordPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('#reset-code')).toBeNull();
    type(el, '#reset-new', 'a brand new long sentence');
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    (await nextRequest(controller, '/api/auth/password/reset', 'POST')).flush(
      problem(401, 'second_factor_required: x'),
      { status: 401, statusText: 'Unauthorized' },
    );
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('#reset-code')).not.toBeNull();
    expect(el.textContent).toContain('A new password never skips two-step sign-in.');
    type(el, '#reset-code', '123456');
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(controller, '/api/auth/password/reset', 'POST');
    expect(req.request.body).toEqual({
      token: 'rst',
      password: 'a brand new long sentence',
      code: '123456',
    });
    req.flush(null, { status: 204, statusText: 'No Content' });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Password changed. Sign in with your new password.');
  });

  it('reset: a recovery code can stand in for the app code', async () => {
    setup('t=rst');
    const fixture = TestBed.createComponent(ResetPasswordPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    type(el, '#reset-new', 'a brand new long sentence');
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    (await nextRequest(controller, '/api/auth/password/reset', 'POST')).flush(
      problem(401, 'second_factor_required: x'),
      { status: 401, statusText: 'Unauthorized' },
    );
    await tick();
    fixture.detectChanges();
    const toggle = [...el.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('Use a recovery code'),
    )!;
    toggle.click();
    fixture.detectChanges();
    type(el, '#reset-code', 'aaaa-bbbb');
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(controller, '/api/auth/password/reset', 'POST');
    expect(req.request.body.recovery_code).toBe('aaaa-bbbb');
    req.flush(null, { status: 204, statusText: 'No Content' });
    await tick();
  });

  it('reset: a person who lost the codes too asks for a recovery link (REQ-ACCT-REG-15)', async () => {
    setup('t=rst');
    const fixture = TestBed.createComponent(ResetPasswordPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    type(el, '#reset-new', 'a brand new long sentence');
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    (await nextRequest(controller, '/api/auth/password/reset', 'POST')).flush(
      problem(401, 'second_factor_required: x'),
      { status: 401, statusText: 'Unauthorized' },
    );
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('[data-testid="lost-both"]')).toBeNull();
    [...el.querySelectorAll('button')]
      .find((b) => b.textContent?.includes('Use a recovery code'))!
      .click();
    fixture.detectChanges();
    el.querySelector<HTMLButtonElement>('[data-testid="lost-both"]')!.click();
    const req = await nextRequest(controller, '/api/auth/password/reset/lost-factor', 'POST');
    expect(req.request.body).toEqual({ token: 'rst' });
    req.flush({ accepted: true }, { status: 202, statusText: 'Accepted' });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('[data-testid="recovery-sent"]')).not.toBeNull();
  });

  it('invite: chooses the first password, then offers sign-in (REQ-UX-HELP-8)', async () => {
    setup('t=inv-1', { kind: 'invite' });
    const fixture = TestBed.createComponent(ResetPasswordPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('Choose your password');
    expect(el.textContent).not.toContain('is signed out');
    type(el, '#reset-new', 'a phrase only I know');
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(controller, '/api/auth/invite/accept', 'POST');
    expect(req.request.body).toEqual({ token: 'inv-1', password: 'a phrase only I know' });
    req.flush(null, { status: 204, statusText: 'No Content' });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Your account is ready');
    expect(el.querySelector('a[href="/login"]')).not.toBeNull();
  });

  it('invite: an old link says who to ask, with no reset link', async () => {
    setup('t=inv-1', { kind: 'invite' });
    const fixture = TestBed.createComponent(ResetPasswordPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    type(el, '#reset-new', 'a phrase only I know');
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    (await nextRequest(controller, '/api/auth/invite/accept', 'POST')).flush(
      { ...problem(400, 'link_invalid: old'), code: 'link_invalid' },
      { status: 400, statusText: 'Bad Request' },
    );
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Ask the admin who invited you');
    expect(el.querySelector('a[href="/password/forgot"]')).toBeNull();
  });
});
