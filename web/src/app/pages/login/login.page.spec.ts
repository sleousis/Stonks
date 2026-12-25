import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import type { WritableSignal } from '@angular/core';
import { Router, provideRouter } from '@angular/router';
import { SwPush } from '@angular/service-worker';
import { of } from 'rxjs';

import { provideApi } from '../../api/provide-api';
import { AuthTokenService } from '../../core/auth/auth-token.service';
import { SessionService } from '../../core/auth/session.service';
import { PASSKEYS, type Passkeys } from '../../core/auth/webauthn';
import { KEPT_FORM_KEY } from '../../core/forms/kept-form';
import { ToastService } from '../../core/notify/toast.service';
import { DEVICE_INFO, NOTIFICATION_API } from '../../core/pwa/notification-permission.service';
import { PUSH_SUBSCRIPTION_API } from '../../core/pwa/push-subscription-api';
import { TRADER, UNAUTHORIZED, problem } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { pasteIsBlocked } from '../../../testing/paste';
import { LoginPage } from './login.page';

const SIGNUP_OPEN = {
  mode: 'open',
  email_available: true,
  captcha: { provider: 'none', site_key: null },
  versions: { terms: 1, privacy: 1, risk: 1 },
  password: { min: 12, max: 256 },
};

describe('LoginPage', () => {
  let fixture: ComponentFixture<LoginPage>;
  let controller: HttpTestingController;
  let navigate: ReturnType<typeof vi.spyOn>;
  let passkeys: Passkeys;
  /** The browser's question about notifications. */
  const ask = vi.fn(async () => 'default' as NotificationPermission);

  beforeEach(() => {
    ask.mockClear();
    passkeys = {
      supported: () => true,
      create: vi.fn(),
      get: vi.fn(async () => ({ id: 'cred-1', type: 'public-key', response: {} })),
    };
    sessionStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: NOTIFICATION_API,
          useValue: { permission: 'default', requestPermission: ask },
        },
        { provide: DEVICE_INFO, useValue: { ios: false, standalone: false, userAgent: 'test' } },
        { provide: PASSKEYS, useFactory: () => passkeys },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    navigate = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
  });

  afterEach(() => {
    // The sign-up mode for the line under the ticket: answered where a test cares.
    for (const req of controller.match('/api/auth/signup')) req.flush(SIGNUP_OPEN);
    controller.verify();
  });

  function render(
    inputs: { step?: string; next?: string; idle?: string; confirmed?: string } = {},
  ) {
    fixture = TestBed.createComponent(LoginPage);
    if (inputs.step) fixture.componentRef.setInput('step', inputs.step);
    if (inputs.next) fixture.componentRef.setInput('next', inputs.next);
    if (inputs.idle) fixture.componentRef.setInput('idle', inputs.idle);
    if (inputs.confirmed) fixture.componentRef.setInput('confirmed', inputs.confirmed);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function type(el: HTMLElement, selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  function submit(el: HTMLElement) {
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
  }

  async function settle() {
    await tick();
    fixture.detectChanges();
  }

  function heading(el: HTMLElement) {
    return el.querySelector('h1')!.textContent?.trim();
  }

  it('signs in with a password and a code, then goes where it was heading', async () => {
    const el = render({ next: '/lab' });
    expect(heading(el)).toBe('Sign in');
    type(el, '#login-email', ' ann@example.com ');
    type(el, '#login-password', 'secret');
    submit(el);

    const login = await nextRequest(controller, '/api/auth/login', 'POST');
    expect(login.request.body).toEqual({ email: 'ann@example.com', password: 'secret' });
    login.flush({ user_id: 'usr_1', display_name: 'Ann', next_step: 'verify', csrf_token: 'c' });
    await settle();
    expect(heading(el)).toBe('Enter your code');

    // REQ-ACCT-UX-8: the number keyboard, and the code the phone offers.
    expect(el.querySelector('#verify-code')!.getAttribute('inputmode')).toBe('numeric');
    expect(el.querySelector('#verify-code')!.getAttribute('autocomplete')).toBe('one-time-code');
    type(el, '#verify-code', '123 456');
    submit(el);
    const verify = await nextRequest(controller, '/api/auth/mfa/verify', 'POST');
    expect(verify.request.body).toEqual({ code: '123456' });
    verify.flush({ method: 'totp', csrf_token: 'c2', recovery_codes_left: 10 });
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    await settle();
    expect(navigate).toHaveBeenCalledWith('/lab');
  });

  it('signs in with a passkey when the account has one (REQ-UX-PHONE-11)', async () => {
    const el = render({ next: '/lab' });
    type(el, '#login-email', 'ann@example.com');
    type(el, '#login-password', 'secret');
    submit(el);
    (await nextRequest(controller, '/api/auth/login', 'POST')).flush({
      user_id: 'usr_1',
      display_name: 'Ann',
      next_step: 'verify',
      csrf_token: 'c',
      passkey: true,
    });
    await settle();
    const button = el.querySelector<HTMLButtonElement>('[data-testid="use-passkey"]')!;
    expect(button.textContent).toContain('Use passkey or fingerprint');
    // The code stays on offer next to it.
    expect(el.querySelector('#verify-code')).not.toBeNull();
    button.click();
    const options = await nextRequest(controller, '/api/auth/passkeys/verify/options', 'POST');
    options.flush({ options: { challenge: 'abc', rpId: 'localhost' } });
    await tick();
    expect(passkeys.get).toHaveBeenCalledWith({ challenge: 'abc', rpId: 'localhost' });
    const verify = await nextRequest(controller, '/api/auth/passkeys/verify', 'POST');
    expect(verify.request.body).toEqual({
      credential: { id: 'cred-1', type: 'public-key', response: {} },
    });
    verify.flush({ method: 'passkey', csrf_token: 'c2', recovery_codes_left: 10 });
    (await nextRequest(controller, '/api/auth/me')).flush({ ...TRADER, passkeys: 1 });
    await settle();
    expect(navigate).toHaveBeenCalledWith('/lab');
  });

  it('says a closed passkey prompt plainly and keeps the code form', async () => {
    passkeys.get = vi.fn(async () => {
      throw Object.assign(new Error('x'), { name: 'NotAllowedError' });
    });
    const el = render();
    type(el, '#login-email', 'ann@example.com');
    type(el, '#login-password', 'secret');
    submit(el);
    (await nextRequest(controller, '/api/auth/login', 'POST')).flush({
      user_id: 'usr_1',
      display_name: 'Ann',
      next_step: 'verify',
      csrf_token: 'c',
      passkey: true,
    });
    await settle();
    el.querySelector<HTMLButtonElement>('[data-testid="use-passkey"]')!.click();
    (await nextRequest(controller, '/api/auth/passkeys/verify/options', 'POST')).flush({
      options: { challenge: 'abc' },
    });
    await settle();
    await settle();
    expect(el.textContent).toContain('The passkey prompt was closed or timed out');
    expect(el.querySelector('#verify-code')).not.toBeNull();
    expect(navigate).not.toHaveBeenCalled();
  });

  it('offers no passkey button when the account has none', async () => {
    const el = render();
    type(el, '#login-email', 'ann@example.com');
    type(el, '#login-password', 'secret');
    submit(el);
    (await nextRequest(controller, '/api/auth/login', 'POST')).flush({
      user_id: 'usr_1',
      display_name: 'Ann',
      next_step: 'verify',
      csrf_token: 'c',
    });
    await settle();
    expect(el.querySelector('[data-testid="use-passkey"]')).toBeNull();
  });

  it('says that a half-filled form was not saved and comes back (REQ-ACCT-SESS-13)', () => {
    expect(render().textContent).not.toContain('What you typed');
    sessionStorage.setItem(
      KEPT_FORM_KEY,
      JSON.stringify({ userId: 'u1', path: '/x', at: Date.now(), fields: [] }),
    );
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    expect(render({ idle: '1' }).textContent).toContain('What you typed was not saved or sent');
  });

  it('says why after an idle sign-out (REQ-UX-A11Y-9)', () => {
    const el = render({ idle: '1' });
    expect(el.querySelector('[role="status"].callout')?.textContent).toContain(
      'signed out after a long time without activity',
    );
    expect(render().querySelector('.callout[role="status"]')).toBeNull();
  });

  it('shows a wrong password inline', async () => {
    const el = render();
    type(el, '#login-email', 'ann@example.com');
    type(el, '#login-password', 'nope');
    submit(el);
    (await nextRequest(controller, '/api/auth/login', 'POST')).flush(
      problem(401, 'invalid_credentials'),
      UNAUTHORIZED,
    );
    await settle();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('did not match');
    expect(el.querySelector('[role="alert"]')?.textContent).not.toContain('Forgot');
    expect(heading(el)).toBe('Sign in');
  });

  it('says how to get a forgotten password back, and after two wrong tries (FR-19)', async () => {
    const el = render();
    const forgot = el.querySelector<HTMLAnchorElement>('a.forgot')!;
    expect(forgot.textContent?.trim()).toBe('Forgot your password?');
    expect(forgot.getAttribute('href')).toBe('/password/forgot');
    for (let i = 0; i < 2; i++) {
      type(el, '#login-email', 'ann@example.com');
      type(el, '#login-password', 'nope');
      submit(el);
      (await nextRequest(controller, '/api/auth/login', 'POST')).flush(
        problem(401, 'invalid_credentials'),
        UNAUTHORIZED,
      );
      await settle();
    }
    expect(el.querySelector('[role="alert"]')?.textContent).toContain(
      'Forgot your password? Use the link below to reset it.',
    );
  });

  it('says too many tries with the minutes, the same for any email (REQ-UX-SEC-4)', async () => {
    const said: string[] = [];
    for (const email of ['ann@example.com', 'nobody@example.com']) {
      const el = render();
      for (let i = 0; i < 6; i++) {
        type(el, '#login-email', email);
        type(el, '#login-password', 'nope');
        submit(el);
        const req = await nextRequest(controller, '/api/auth/login', 'POST');
        if (i < 5) req.flush(problem(401, 'invalid_credentials'), UNAUTHORIZED);
        else
          req.flush(problem(429, 'too_many_attempts'), {
            status: 429,
            statusText: 'Too Many Requests',
            headers: { 'Retry-After': '840' },
          });
        await settle();
      }
      said.push(el.querySelector('[role="alert"]')!.textContent!.trim());
      expect(el.querySelector<HTMLInputElement>('#login-email')!.value).toBe(email);
    }
    expect(said[0]).toBe('Too many tries. Wait 14 minutes, then try again.');
    expect(said[1]).toBe(said[0]);
  });

  describe('when sign-in cannot reach Stonks', () => {
    const UNREACHABLE = "Can't reach Stonks. Check your connection or Tailscale, then try again.";

    async function failSignIn(el: HTMLElement, fail: (req: TestRequest) => void) {
      type(el, '#login-email', 'ann@example.com');
      type(el, '#login-password', 'secret');
      submit(el);
      fail(await nextRequest(controller, '/api/auth/login', 'POST'));
      await settle();
      return el.querySelector('[role="alert"]')?.textContent?.trim();
    }

    it('says so when the request never got out (offline, DNS, TLS)', async () => {
      const el = render();
      const alert = await failSignIn(el, (req) =>
        req.error(new ProgressEvent('error'), { status: 0, statusText: 'Unknown Error' }),
      );
      expect(alert).toBe(UNREACHABLE);
      expect(heading(el)).toBe('Sign in');
    });

    for (const status of [502, 503, 504]) {
      it(`says so for a proxy ${status}, never "Nothing was changed"`, async () => {
        const el = render();
        const alert = await failSignIn(el, (req) =>
          req.flush('<html><body>Bad gateway</body></html>', { status, statusText: 'Gateway' }),
        );
        expect(alert).toBe(UNREACHABLE);
        expect(alert).not.toContain('Nothing was changed');
        expect(alert).not.toContain('tell your admin');
      });
    }

    it('never counts a lost connection as a wrong password', async () => {
      const el = render();
      for (let i = 0; i < 2; i++) {
        const alert = await failSignIn(el, (req) =>
          req.error(new ProgressEvent('error'), { status: 0, statusText: 'Unknown Error' }),
        );
        expect(alert).toBe(UNREACHABLE);
      }
    });
  });

  it('asks for both fields before sending anything', async () => {
    const el = render();
    submit(el);
    await settle();
    expect(el.textContent).toContain('Enter your email.');
    expect(el.textContent).toContain('Enter your password.');
    // Each error is joined to its field, so a screen reader reads it on focus.
    const email = el.querySelector('#login-email')!;
    expect(email.getAttribute('aria-describedby')).toBe('login-email-error');
    expect(el.querySelector('#login-email-error')?.textContent).toContain('Enter your email.');
  });

  it('is the sign-in ticket with no money stamp and no loop back to the landing page', () => {
    const el = render({ next: '/lab' });
    // F26: the ticket head holds the title and a neutral stamp.
    expect(el.querySelector('.card-head h1')?.textContent?.trim()).toBe('Sign in');
    expect(el.querySelector('.door-stamp')?.textContent?.trim()).toBe('Account');
    // F27: signing in moves no money, so no PAPER or LIVE stamp.
    expect(el.querySelector('app-mode-stamp')).toBeNull();
    // Open sign-up (REQ-ACCT-SIGNUP-3, L4): the one link under the ticket is sign-up.
    const link = el.querySelector<HTMLAnchorElement>('.foot a')!;
    expect(link.textContent?.trim()).toBe('New here? Create an account');
    expect(link.getAttribute('href')).toBe('/signup');
    expect(el.textContent).not.toContain('No public sign-up');
    expect(el.textContent).not.toContain('private');
  });

  it('says to ask an admin, with no sign-up link, when sign-up is closed (D3)', async () => {
    const el = render();
    (await nextRequest(controller, '/api/auth/signup')).flush({ ...SIGNUP_OPEN, mode: 'closed' });
    await settle();
    expect(el.querySelector('.foot a')).toBeNull();
    expect(el.querySelector('.foot')?.textContent?.trim()).toBe('Need an account? Ask an admin.');
  });

  it('after a correct password, says the email is not confirmed and offers a new link (D15)', async () => {
    const el = render();
    type(el, '#login-email', 'new@example.com');
    type(el, '#login-password', 'a long password here');
    submit(el);
    (await nextRequest(controller, '/api/auth/login', 'POST')).flush(
      { ...problem(403, 'email_unverified: confirm your email first'), code: 'email_unverified' },
      { status: 403, statusText: 'Forbidden' },
    );
    await settle();
    expect(heading(el)).toBe('Sign in');
    expect(el.textContent).toContain('Confirm your email first. Check your inbox for our link.');
    const resend = Array.from(el.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Send the link again'),
    )!;
    resend.click();
    const req = await nextRequest(controller, '/api/auth/signup/resend', 'POST');
    expect(req.request.body).toEqual({ email: 'new@example.com' });
    req.flush(null, { status: 202, statusText: 'Accepted' });
    await settle();
    expect(resend.textContent).toMatch(/Send again in \d+ s/);
  });

  it('after a correct password, says the account waits for an admin (D16)', async () => {
    const el = render();
    type(el, '#login-email', 'new@example.com');
    type(el, '#login-password', 'a long password here');
    submit(el);
    (await nextRequest(controller, '/api/auth/login', 'POST')).flush(
      problem(403, 'awaiting_approval: an admin has not approved this account'),
      { status: 403, statusText: 'Forbidden' },
    );
    await settle();
    expect(el.textContent).toContain('Your account is waiting for an admin to approve it.');
    expect(el.textContent).not.toContain('Send the link again');
  });

  it('asks to accept the notices that changed before anything else (5.8)', async () => {
    const el = render({ step: 'consent', next: '/orders' });
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    (await nextRequest(controller, '/api/auth/consents')).flush([
      { kind: 'terms', version: 2, due: true, accepted_at: null, accepted_version: null },
      { kind: 'privacy', version: 1, due: false, accepted_at: null, accepted_version: null },
      { kind: 'risk', version: 2, due: true, accepted_at: null, accepted_version: null },
    ]);
    await settle();
    expect(heading(el)).toBe('Before you continue');
    expect(el.textContent).toContain(
      'We updated the Terms and the Risk notice. Read them and accept to continue.',
    );
    const accept = Array.from(el.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Accept and continue'),
    )!;
    expect(accept.disabled).toBe(true);
    // Closing and stopping never wait for the notices (REQ-ACCT-REG-5).
    const links = Array.from(el.querySelectorAll('.links a')).map((a) => a.getAttribute('href'));
    expect(links).toEqual(['/orders', '/ops/halts']);
    for (const box of Array.from(el.querySelectorAll<HTMLInputElement>('.consents input'))) {
      box.click();
    }
    fixture.detectChanges();
    expect(accept.disabled).toBe(false);
    accept.click();
    const post = await nextRequest(controller, '/api/auth/consents', 'POST');
    expect(post.request.body).toEqual({ kinds: ['terms', 'risk'] });
    post.flush([]);
    await settle();
    expect(navigate).toHaveBeenCalledWith('/orders');
  });

  it('lets a no to the notices read on, sign out or delete the account (REQ-ACCT-REG-6)', async () => {
    const el = render({ step: 'consent', next: '/insights' });
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    (await nextRequest(controller, '/api/auth/consents')).flush([
      { kind: 'terms', version: 2, due: true, accepted_at: null, accepted_version: null },
    ]);
    await settle();
    const button = (text: string) =>
      Array.from(el.querySelectorAll<HTMLButtonElement>('.links button')).find(
        (b) => b.textContent?.trim() === text,
      )!;
    expect(button('Sign out')).toBeDefined();
    expect(TestBed.inject(SessionService).consentDeclined()).toBe(false);
    button('Look around without accepting').click();
    expect(TestBed.inject(SessionService).consentDeclined()).toBe(true);
    expect(navigate).toHaveBeenCalledWith('/insights');
    button('Delete my account').click();
    expect(navigate).toHaveBeenCalledWith('/profile#data');
  });

  it('first login: QR code, confirm, recovery codes once, then the push offer', async () => {
    const el = render();
    type(el, '#login-email', 'ann@example.com');
    type(el, '#login-password', 'secret');
    submit(el);
    (await nextRequest(controller, '/api/auth/login', 'POST')).flush({
      user_id: 'usr_1',
      display_name: 'Ann',
      next_step: 'enrol',
      csrf_token: 'c',
    });
    (await nextRequest(controller, '/api/auth/mfa/enrol', 'POST')).flush({
      secret: 'JBSWY3DPEHPK3PXP',
      otpauth_uri: 'otpauth://totp/Stonks:ann?secret=JBSWY3DPEHPK3PXP&issuer=Stonks',
    });
    await settle();
    expect(heading(el)).toBe('Set up your authenticator app');
    expect(el.querySelector('app-qr-code svg path')?.getAttribute('d')).toMatch(/^M/);
    expect(el.textContent).toContain('JBSW Y3DP EHPK 3PXP');
    // UX-11: a phone cannot scan its own screen.
    const link = el.querySelector<HTMLAnchorElement>('a.app-link')!;
    expect(link.getAttribute('href')).toBe(
      'otpauth://totp/Stonks:ann?secret=JBSWY3DPEHPK3PXP&issuer=Stonks',
    );
    expect(link.textContent?.trim()).toBe('Add to authenticator app');
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    el.querySelector<HTMLButtonElement>('app-copy-button button')!.click();
    await settle();
    expect(writeText).toHaveBeenCalledWith('JBSWY3DPEHPK3PXP');

    // REQ-UX-A11Y-14: a computer or a password manager will do, no phone needed.
    const kinds = el.querySelector('.app-kinds')!.textContent!;
    expect(kinds).toContain('On a phone: Google Authenticator');
    expect(kinds).toContain('On a computer: KeePassXC');
    expect(kinds).toContain('In a password manager: 1Password');

    // REQ-ACCT-UX-8: the number keyboard, and the code the phone offers.
    expect(el.querySelector('#enrol-code')!.getAttribute('inputmode')).toBe('numeric');
    expect(el.querySelector('#enrol-code')!.getAttribute('autocomplete')).toBe('one-time-code');
    type(el, '#enrol-code', '123456');
    submit(el);
    (await nextRequest(controller, '/api/auth/mfa/enrol/confirm', 'POST')).flush({
      method: 'totp',
      csrf_token: 'c2',
      recovery_codes: ['aaaa-1111', 'bbbb-2222'],
      recovery_codes_left: 10,
    });
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    await settle();
    expect(heading(el)).toBe('Save your recovery codes');
    expect(el.textContent).toContain('aaaa-1111');

    const cont = [...el.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === 'Continue',
    )!;
    expect(cont.disabled).toBe(true);
    el.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click();
    fixture.detectChanges();
    expect(cont.disabled).toBe(false);
    cont.click();
    // Their setup guide is done, so alerts on this device are offered here.
    (await nextRequest(controller, '/api/onboarding')).flush({ steps: [], show: false });
    await settle();
    await settle();
    expect(heading(el)).toBe('Get alerts on this device?');
    // Alert settings is its own page under Notifications, not a Settings tab.
    expect(el.textContent).toContain('You can change this later in Notifications, Alert settings.');

    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Not now')!.click();
    await settle();
    expect(navigate).toHaveBeenCalledWith('/');
  });

  describe('after the recovery codes of a first sign-in', () => {
    async function saveCodes(inputs: { next?: string } = {}) {
      const el = render(inputs);
      const page = fixture.componentInstance as unknown as {
        current: WritableSignal<string>;
        savedCodes: WritableSignal<boolean>;
      };
      page.current.set('codes');
      page.savedCodes.set(true);
      fixture.detectChanges();
      [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Continue')!.click();
      return el;
    }

    it('a new person goes to the setup guide, which asks about alerts (REQ-UX-PHONE-13)', async () => {
      await saveCodes();
      (await nextRequest(controller, '/api/onboarding')).flush({ steps: [], show: true });
      await settle();
      expect(navigate).toHaveBeenCalledWith('/welcome');
      expect(ask).not.toHaveBeenCalled();
    });

    it('someone heading to a page still gets there, and no prompt opens by itself', async () => {
      const el = await saveCodes({ next: '/orders' });
      await settle();
      controller.expectNone('/api/onboarding');
      expect(heading(el)).toBe('Get alerts on this device?');
      expect(ask).not.toHaveBeenCalled();
      [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Not now')!.click();
      await settle();
      expect(navigate).toHaveBeenCalledWith('/orders');
    });

    it('carries on when the guide cannot load', async () => {
      const el = await saveCodes();
      (await nextRequest(controller, '/api/onboarding')).flush(
        { title: 'x', status: 500 },
        { status: 500, statusText: 'Server Error' },
      );
      await settle();
      await settle();
      expect(heading(el)).toBe('Get alerts on this device?');
    });
  });

  describe('an account its owner asked to delete (REQ-UX-STATE-5)', () => {
    async function askedToKeep() {
      const el = render();
      type(el, '#login-email', 'ann@example.com');
      type(el, '#login-password', 'secret');
      submit(el);
      (await nextRequest(controller, '/api/auth/login', 'POST')).flush({
        user_id: 'usr_1',
        display_name: 'Ann',
        next_step: 'verify',
        csrf_token: 'c',
        deletion_due_at: '2026-12-21T12:00:00Z',
      });
      await settle();
      return el;
    }
    const press = (el: HTMLElement, text: string) =>
      [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!.click();

    it('says the day and asks before the code that keeps it', async () => {
      const el = await askedToKeep();
      expect(heading(el)).toBe('Keep your account?');
      expect(el.querySelector('[data-testid="keep-account"]')?.textContent?.trim()).toBe(
        'Your account will be deleted on 2026-12-21. Keep it?',
      );
      expect(el.querySelector('#verify-code')).toBeNull();
      press(el, 'Keep my account');
      await settle();
      expect(heading(el)).toBe('Enter your code');
    });

    it('leaves the deletion alone on no, and signs out', async () => {
      const el = await askedToKeep();
      const logout = vi
        .spyOn(TestBed.inject(SessionService), 'logout')
        .mockResolvedValue(undefined);
      press(el, 'Delete it as planned');
      await settle();
      expect(logout).toHaveBeenCalled();
      controller.expectNone('/api/auth/mfa/verify');
    });

    it('asks too when the landing page took the password', async () => {
      const session = TestBed.inject(SessionService);
      const login = session.login('ann@example.com', 'secret');
      (await nextRequest(controller, '/api/auth/login', 'POST')).flush({
        user_id: 'usr_1',
        display_name: 'Ann',
        next_step: 'verify',
        csrf_token: 'c',
        deletion_due_at: '2026-12-21T12:00:00Z',
      });
      await login;
      const el = render({ step: 'code' });
      expect(heading(el)).toBe('Keep your account?');
    });
  });

  it('says the email is confirmed when it comes from that link', () => {
    const el = render({ confirmed: '1' });
    expect(el.querySelector('.callout[role="status"]')?.textContent?.trim()).toBe(
      'Email confirmed. Sign in to set up your authenticator app.',
    );
  });

  it('works with password managers and paste (REQ-QUAL-A11Y-7)', () => {
    const el = render();
    const fill = (sel: string) => el.querySelector(sel)!.getAttribute('autocomplete');
    expect(fill('#login-email')).toBe('username');
    expect(fill('#login-password')).toBe('current-password');
    expect(pasteIsBlocked(el)).toEqual([]);
    const current = (fixture.componentInstance as unknown as { current: WritableSignal<string> })
      .current;
    for (const step of ['enrol', 'verify']) {
      current.set(step);
      fixture.detectChanges();
      expect(fill(`#${step}-code`)).toBe('one-time-code');
      expect(pasteIsBlocked(el)).toEqual([]);
    }
    [...el.querySelectorAll('button')]
      .find((b) => b.textContent?.includes('recovery code'))!
      .click();
    fixture.detectChanges();
    expect(pasteIsBlocked(el)).toEqual([]);
  });

  it('after a reload mid sign-in, asks for the code when an app is already set up', async () => {
    const el = render({ step: 'code' });
    (await nextRequest(controller, '/api/auth/mfa/enrol', 'POST')).flush(
      problem(409, 'a second factor is already set up'),
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    expect(heading(el)).toBe('Enter your code');
  });

  it('accepts a recovery code', async () => {
    const el = render({ step: 'code' });
    (await nextRequest(controller, '/api/auth/mfa/enrol', 'POST')).flush(problem(409, 'x'), {
      status: 409,
      statusText: 'Conflict',
    });
    await settle();
    [...el.querySelectorAll('button')]
      .find((b) => b.textContent?.includes('recovery code'))!
      .click();
    fixture.detectChanges();
    type(el, '#verify-recovery', 'aaaa-1111');
    submit(el);
    const verify = await nextRequest(controller, '/api/auth/mfa/verify', 'POST');
    expect(verify.request.body).toEqual({ recovery_code: 'aaaa-1111' });
    verify.flush({ method: 'recovery_code', csrf_token: 'c', recovery_codes_left: 9 });
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    await settle();
    expect(navigate).toHaveBeenCalledWith('/');
  });

  it('mails a recovery link when the recovery codes are lost too (REQ-ACCT-REG-15)', async () => {
    const el = render({ step: 'code' });
    (await nextRequest(controller, '/api/auth/mfa/enrol', 'POST')).flush(problem(409, 'x'), {
      status: 409,
      statusText: 'Conflict',
    });
    await settle();
    expect(el.querySelector('[data-testid="lost-both"]')).toBeNull();
    [...el.querySelectorAll('button')]
      .find((b) => b.textContent?.includes('recovery code'))!
      .click();
    fixture.detectChanges();
    el.querySelector<HTMLButtonElement>('[data-testid="lost-both"]')!.click();
    (await nextRequest(controller, '/api/auth/mfa/recovery', 'POST')).flush(
      { accepted: true },
      { status: 202, statusText: 'Accepted' },
    );
    await settle();
    expect(el.querySelector('[data-testid="recovery-sent"]')?.textContent).toContain(
      'Check your email and open the link.',
    );
  });

  it('names the phone clock after three wrong codes in a row (REQ-ACCT-MFA-11)', async () => {
    const el = render({ step: 'code' });
    (await nextRequest(controller, '/api/auth/mfa/enrol', 'POST')).flush(problem(409, 'conflict'), {
      status: 409,
      statusText: 'Conflict',
    });
    await settle();
    const alert = () => el.querySelector('[role="alert"]')?.textContent ?? '';
    for (let i = 1; i <= 3; i++) {
      type(el, '#verify-code', `00000${i}`);
      submit(el);
      (await nextRequest(controller, '/api/auth/mfa/verify', 'POST')).flush(
        problem(401, 'invalid_credentials'),
        UNAUTHORIZED,
      );
      await settle();
      expect(alert()).toContain('did not match');
      if (i < 3) expect(alert()).not.toContain('clock');
    }
    expect(alert()).toContain("Your phone's clock may be off");
    expect(alert()).toContain('Turn on automatic date and time');
  });

  it('sends a locked account to an admin (REQ-ACCT-MFA-10)', async () => {
    const el = render({ step: 'code' });
    (await nextRequest(controller, '/api/auth/mfa/enrol', 'POST')).flush(problem(409, 'conflict'), {
      status: 409,
      statusText: 'Conflict',
    });
    await settle();
    type(el, '#verify-code', '000000');
    submit(el);
    (await nextRequest(controller, '/api/auth/mfa/verify', 'POST')).flush(
      problem(403, 'mfa_locked'),
      { status: 403, statusText: 'Forbidden' },
    );
    await settle();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain(
      'Ask an admin to reset your authenticator app.',
    );
  });

  /** The server answers that reads need no credential: local work and scripts. */
  function openMode() {
    TestBed.inject(SessionService)['statusSignal'].set('open');
  }

  it('keeps token mode working: a valid API token signs in for this tab', async () => {
    openMode();
    const el = render();
    type(el, '#login-token', 'stk_abc');
    el.querySelector<HTMLFormElement>('#token-form')!.dispatchEvent(new Event('submit'));
    const me = await nextRequest(controller, '/api/auth/me');
    expect(me.request.headers.get('Authorization')).toBe('Bearer stk_abc');
    me.flush({ ...TRADER, via: 'token' });
    await settle();
    expect(navigate).toHaveBeenCalledWith('/');
    expect(TestBed.inject(AuthTokenService).token()).toBe('stk_abc');
  });

  it('drops a token the API rejects', async () => {
    openMode();
    const el = render();
    type(el, '#login-token', 'wrong');
    el.querySelector<HTMLFormElement>('#token-form')!.dispatchEvent(new Event('submit'));
    (await nextRequest(controller, '/api/auth/me')).flush(
      problem(401, 'not_authenticated'),
      UNAUTHORIZED,
    );
    await settle();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('token did not work');
    expect(TestBed.inject(AuthTokenService).token()).toBeNull();
  });

  it('shows the API-token path only in token mode, under For scripts (UX-43, FR-15)', () => {
    expect(render().querySelector('#login-token')).toBeNull();
    fixture.destroy();
    openMode();
    const details = render().querySelector('details')!;
    expect(details.querySelector('summary')?.textContent?.trim()).toBe('For scripts');
  });

  it('shows a wait, not the password form, on a reload mid sign-in (UX-70)', async () => {
    const el = render({ step: 'code' });
    expect(heading(el)).toBe('Signing in');
    expect(el.querySelector('[role="status"]')?.textContent?.trim()).toBe('One moment…');
    expect(el.querySelector('#login-password')).toBeNull();
    (await nextRequest(controller, '/api/auth/mfa/enrol', 'POST')).flush(problem(409, 'x'), {
      status: 409,
      statusText: 'Conflict',
    });
    await settle();
    expect(heading(el)).toBe('Enter your code');
  });

  it('with no VAPID key the push step stays and explains (UX-46)', async () => {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: NOTIFICATION_API,
          useValue: { permission: 'default', requestPermission: async () => 'granted' },
        },
        { provide: DEVICE_INFO, useValue: { ios: false, standalone: false, userAgent: 'test' } },
        { provide: SwPush, useValue: { isEnabled: true, subscription: of(null) } },
        {
          provide: PUSH_SUBSCRIPTION_API,
          useValue: { vapidPublicKey: async () => null, save: vi.fn(), remove: vi.fn() },
        },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    navigate = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    const el = render();
    (fixture.componentInstance as unknown as { current: WritableSignal<string> }).current.set(
      'push',
    );
    fixture.detectChanges();
    [...el.querySelectorAll('button')]
      .find((b) => b.textContent?.includes('Turn on alerts'))!
      .click();
    await settle();
    await settle();
    expect(heading(el)).toBe('Get alerts on this device?');
    expect(el.textContent).toContain('This server cannot send alerts yet');
    expect(el.textContent).toContain(
      'You can turn them on later in Notifications, Alert settings.',
    );
    expect(navigate).not.toHaveBeenCalled();
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Continue')!.click();
    await settle();
    expect(navigate).toHaveBeenCalledWith('/');
  });

  describe('a first password an admin set (REQ-ACCT-AUTH-12)', () => {
    const DUE = { ...TRADER, password_change_due: true };

    async function openStep() {
      const el = render({ step: 'new-password', next: '/lab' });
      (await nextRequest(controller, '/api/auth/me')).flush(DUE);
      await settle();
      return el;
    }

    it('asks for an own password before it goes anywhere', async () => {
      const el = await openStep();
      expect(heading(el)).toBe('Choose your own password');
      expect(navigate).not.toHaveBeenCalled();
      type(el, '#first-current', 'the first password');
      type(el, '#first-new', 'short');
      submit(el);
      fixture.detectChanges();
      expect(el.querySelector('#first-new-error')?.textContent).toContain('at least 12');
      controller.expectNone('/api/auth/password');

      type(el, '#first-new', 'the first password');
      submit(el);
      (await nextRequest(controller, '/api/auth/password', 'POST')).flush(
        { ...problem(422, 'password_unchanged: choose another'), code: 'password_unchanged' },
        { status: 422, statusText: 'Unprocessable' },
      );
      await settle();
      expect(el.querySelector('#first-new-error')?.textContent).toContain('different password');

      type(el, '#first-new', 'a phrase only I know');
      submit(el);
      const change = await nextRequest(controller, '/api/auth/password', 'POST');
      expect(change.request.body).toEqual({
        current_password: 'the first password',
        new_password: 'a phrase only I know',
      });
      change.flush(null, { status: 204, statusText: 'No Content' });
      (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
      await settle();
      expect(navigate).toHaveBeenCalledWith('/lab');
    });

    it('says so when the password they were given is wrong', async () => {
      const el = await openStep();
      type(el, '#first-current', 'not the password');
      type(el, '#first-new', 'a phrase only I know');
      submit(el);
      (await nextRequest(controller, '/api/auth/password', 'POST')).flush(
        { ...problem(401, 'invalid_credentials: no'), code: 'invalid_credentials' },
        UNAUTHORIZED,
      );
      await settle();
      expect(el.querySelector('[role="alert"]')?.textContent).toContain('did not match');
      expect(heading(el)).toBe('Choose your own password');
    });

    it('carries on when nothing waits', async () => {
      render({ step: 'new-password', next: '/lab' });
      (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
      await settle();
      expect(navigate).toHaveBeenCalledWith('/lab');
    });
  });

  it.each([
    [2, 'You have 2 recovery codes left'],
    [0, 'You have no recovery codes left'],
    [3, null],
  ])('with %i recovery codes left it says %s (REQ-ACCT-MFA-6)', async (left, words) => {
    const info = vi.spyOn(TestBed.inject(ToastService), 'info');
    const el = render();
    type(el, '#login-email', 'ann@example.com');
    type(el, '#login-password', 'secret');
    submit(el);
    (await nextRequest(controller, '/api/auth/login', 'POST')).flush({
      user_id: 'usr_1',
      display_name: 'Ann',
      next_step: 'verify',
      csrf_token: 'c',
    });
    await settle();
    type(el, '#verify-code', '123456');
    submit(el);
    (await nextRequest(controller, '/api/auth/mfa/verify', 'POST')).flush({
      method: 'totp',
      csrf_token: 'c2',
      recovery_codes_left: left,
    });
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    await settle();
    if (words === null) expect(info).not.toHaveBeenCalled();
    else
      expect(info).toHaveBeenCalledWith(expect.stringContaining(words), undefined, {
        label: 'Make new codes',
        link: '/profile#security',
      });
  });
});
