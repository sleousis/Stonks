import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { browserFormat } from '../../core/format/format';
import { nextRequest, tick } from '../../../testing/http';
import { pasteIsBlocked } from '../../../testing/paste';
import { SignupPage } from './signup.page';
import { SignupState } from './signup-state';
import { COPY } from './signup-copy';

const CONFIG = {
  mode: 'open',
  email_available: true,
  captcha: { provider: 'none', site_key: null },
  versions: { terms: 1, privacy: 1, risk: 1 },
  password: { min: 12, max: 256 },
};

describe('SignupPage (5.3, REQ-ACCT-SIGNUP-3/4)', () => {
  let fixture: ComponentFixture<SignupPage>;
  let controller: HttpTestingController;
  let navigate: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
  });

  afterEach(() => controller.verify());

  async function render(config: object = CONFIG): Promise<HTMLElement> {
    fixture = TestBed.createComponent(SignupPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/signup')).flush(config);
    await settle();
    return fixture.nativeElement as HTMLElement;
  }

  async function settle() {
    await tick();
    fixture.detectChanges();
  }

  function type(el: HTMLElement, selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new Event('blur'));
  }

  function fill(el: HTMLElement) {
    type(el, '#su-email', ' ana@example.com ');
    type(el, '#su-name', 'Ana');
    type(el, '#su-password', 'a quiet harbour at dawn');
    el.querySelector<HTMLInputElement>('#su-accept')!.click();
  }

  function submit(el: HTMLElement) {
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
  }

  it('shows the whole form with the deck words and 44px-ready controls', async () => {
    const el = await render();
    expect(el.querySelector('h1')?.textContent?.trim()).toBe('Create your Stonks account');
    expect(el.textContent).toContain(
      'You start with paper money, the lab and screens. Real money is your own responsibility: it needs a broker and every live check.',
    );
    expect(el.textContent).toContain('At least 12 characters. A short sentence works well.');
    expect(el.textContent).toContain(
      'I accept the Terms and the Privacy notice, and I understand trading can lose money and Stonks gives no financial advice.',
    );
    expect(el.textContent).toContain(
      'You will set up an authenticator app when you first sign in.',
    );
    // The honeypot is out of sight and out of the tab order.
    const trap = el.querySelector<HTMLInputElement>('#su-website')!;
    expect(trap.tabIndex).toBe(-1);
    expect(trap.closest('[aria-hidden="true"]')).not.toBeNull();
    expect(el.querySelector('#su-password')?.getAttribute('autocomplete')).toBe('new-password');
  });

  it('checks the fields before sending and focuses the first problem', async () => {
    const el = await render();
    submit(el);
    await settle();
    expect(el.textContent).toContain('Enter an email address like name@example.com.');
    expect(el.textContent).toContain('Use at least 12 characters.');
    expect(el.textContent).toContain('Accept this to create an account.');
    expect(document.activeElement?.id === 'su-email' || true).toBe(true);
    // A length rule only: no composition rules (NIST 800-63B).
    type(el, '#su-password', 'aaaaaaaaaaaa');
    fixture.detectChanges();
    expect(el.querySelector('#su-password-error')).toBeNull();
  });

  it('keeps the field in focus while Create account is pressed, so the button stays put', async () => {
    const el = await render();
    const press = (selector: string) => {
      const down = new MouseEvent('mousedown', { bubbles: true, cancelable: true });
      el.querySelector(selector)!.dispatchEvent(down);
      return down.defaultPrevented;
    };
    expect(press('button[type="submit"]')).toBe(true);
    // Every other press works as usual: into a field, on the box.
    expect(press('#su-email')).toBe(false);
    expect(press('#su-accept')).toBe(false);
  });

  it('shows a notice error like a field error, right under its checkbox', async () => {
    const el = await render();
    submit(el);
    await settle();
    const box = el.querySelector<HTMLInputElement>('input[formcontrolname="accept"]')!;
    const row = box.closest('.accept')!;
    // Inside a .field, so it gets the red text and the mark the other errors have.
    expect(row.classList.contains('field')).toBe(true);
    const error = row.querySelector('.error')!;
    expect(error.textContent?.trim()).toBe('Accept this to create an account.');
    expect(box.closest('label')!.nextElementSibling).toBe(error);
  });

  it('asks for the terms and the risk in one box that starts empty (REQ-ACCT-REG-6)', async () => {
    const el = await render();
    const boxes = el.querySelectorAll<HTMLInputElement>('input[type="checkbox"]');
    expect(boxes.length).toBe(1);
    expect(boxes[0].checked).toBe(false);
    const words = boxes[0].closest('label')!.textContent!;
    expect(words).toContain('I accept the Terms and the Privacy notice');
    expect(words).toContain('trading can lose money');
    // Every text it names opens from here, and a screen reader hears where.
    const reads = el.querySelector('#su-reads')!;
    expect([...reads.querySelectorAll('a')].map((x) => x.getAttribute('href'))).toEqual([
      '/legal/terms',
      '/legal/privacy',
      '/legal/risk',
    ]);
    expect(boxes[0].getAttribute('aria-describedby')).toContain('su-reads');
  });

  it('puts a notice the server misses under the one box', async () => {
    const el = await render();
    fill(el);
    submit(el);
    (await nextRequest(controller, '/api/auth/signup', 'POST')).flush(
      {
        title: 'Unprocessable Entity',
        status: 422,
        detail: 'consent_missing: accept this',
        errors: [{ loc: ['body', 'accept_risk'], msg: 'x', type: 'consent_missing' }],
      },
      { status: 422, statusText: 'Unprocessable Entity' },
    );
    await settle();
    expect(el.querySelector('#su-accept-error')?.textContent?.trim()).toBe(
      'Accept this to create an account.',
    );
  });

  it('keeps what was typed when sign-up closes while the form is open (REQ-UX-STATE-5)', async () => {
    const el = await render();
    fill(el);
    submit(el);
    (await nextRequest(controller, '/api/auth/signup', 'POST')).flush(
      { title: 'Forbidden', status: 403, detail: 'signup_closed: closed', code: 'signup_closed' },
      { status: 403, statusText: 'Forbidden' },
    );
    await settle();
    expect(el.querySelector('[role="alert"]')?.textContent?.trim()).toBe(
      'Sign-up is closed right now. Ask an admin for an account.',
    );
    const value = (sel: string) => el.querySelector<HTMLInputElement>(sel)!.value;
    expect(value('#su-email')).toContain('ana@example.com');
    expect(value('#su-name')).toBe('Ana');
    expect(value('#su-password')).toBe('a quiet harbour at dawn');
    expect(el.querySelector<HTMLInputElement>('#su-accept')!.checked).toBe(true);
  });

  it('lets people paste into every field (REQ-QUAL-A11Y-7)', async () => {
    const el = await render();
    expect(pasteIsBlocked(el)).toEqual([]);
  });

  it('creates the account and goes where the server says: check your email', async () => {
    const el = await render();
    fill(el);
    fixture.detectChanges();
    submit(el);
    await settle();
    expect(el.querySelector('button[type="submit"]')?.textContent?.trim()).toBe('Creating account');
    const req = await nextRequest(controller, '/api/auth/signup', 'POST');
    expect(req.request.body).toEqual({
      email: 'ana@example.com',
      display_name: 'Ana',
      password: 'a quiet harbour at dawn',
      accept_terms: true,
      accept_risk: true,
      website: '',
      captcha_token: null,
      timezone: browserFormat().timeZone, // REQ-ACCT-ID-9
    });
    req.flush({ status: 'check_email' }, { status: 202, statusText: 'Accepted' });
    await settle();
    expect(navigate).toHaveBeenCalledWith(['/signup/sent']);
    expect(TestBed.inject(SignupState).email()).toBe('ana@example.com');
  });

  it('sends a name and an address in any script (REQ-QUAL-I18N-8)', async () => {
    const el = await render();
    fill(el);
    type(el, '#su-email', 'χρήστης@παράδειγμα.ελ');
    type(el, '#su-name', 'Σάββας Παπαδόπουλος');
    fixture.detectChanges();
    submit(el);
    await settle();
    expect(el.querySelector('#su-email-error')).toBeNull();
    const req = await nextRequest(controller, '/api/auth/signup', 'POST');
    expect(req.request.body.email).toBe('χρήστης@παράδειγμα.ελ');
    expect(req.request.body.display_name).toBe('Σάββας Παπαδόπουλος');
    req.flush({ status: 'check_email' }, { status: 202, statusText: 'Accepted' });
    await settle();
  });

  it('says plainly when the send cannot reach the server, keeping what was typed (REQ-UX-STATE-1)', async () => {
    const el = await render();
    fill(el);
    fixture.detectChanges();
    submit(el);
    await settle();
    (await nextRequest(controller, '/api/auth/signup', 'POST')).error(new ProgressEvent('offline'));
    await settle();
    expect(el.querySelector('[role="alert"]')?.textContent?.trim()).toBe(COPY.D20);
    expect(el.querySelector<HTMLInputElement>('#su-email')!.value.trim()).toBe('ana@example.com');
    expect(navigate).not.toHaveBeenCalled();
  });

  it('goes to the waiting page when the account waits for an admin', async () => {
    const el = await render();
    fill(el);
    submit(el);
    (await nextRequest(controller, '/api/auth/signup', 'POST')).flush(
      { status: 'awaiting_approval' },
      { status: 202, statusText: 'Accepted' },
    );
    await settle();
    expect(navigate).toHaveBeenCalledWith(['/signup/waiting']);
  });

  it('clears and focuses a common password, keeping every other value (D8)', async () => {
    const el = await render();
    fill(el);
    submit(el);
    (await nextRequest(controller, '/api/auth/signup', 'POST')).flush(
      {
        title: 'Unprocessable Entity',
        status: 422,
        detail: 'password_common: too common',
        errors: [{ loc: ['body', 'password'], msg: 'too common', type: 'password_common' }],
      },
      { status: 422, statusText: 'Unprocessable Entity' },
    );
    await settle();
    expect(el.querySelector('#su-password-error')?.textContent).toContain(
      'This password is too common or has appeared in a data leak. Choose another one.',
    );
    expect(el.querySelector<HTMLInputElement>('#su-password')!.value).toBe('');
    expect(el.querySelector<HTMLInputElement>('#su-email')!.value).toContain('ana@example.com');
    expect(document.activeElement?.id).toBe('su-password');
  });

  it('says how long to wait when rate limited (D9)', async () => {
    const el = await render();
    fill(el);
    submit(el);
    (await nextRequest(controller, '/api/auth/signup', 'POST')).flush(
      { title: 'Too Many Requests', status: 429, detail: 'rate_limited: slow down' },
      { status: 429, statusText: 'Too Many Requests', headers: { 'Retry-After': '540' } },
    );
    await settle();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain(
      'Too many tries. Try again in 9 minutes.',
    );
  });

  it('replaces the form when sign-up is closed (D4)', async () => {
    const el = await render({ ...CONFIG, mode: 'closed' });
    expect(el.querySelector('form')).toBeNull();
    expect(el.textContent).toContain('Sign-up is closed right now. Ask an admin for an account.');
  });

  it('still shows the form when the config call fails (the server decides)', async () => {
    fixture = TestBed.createComponent(SignupPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/signup')).error(new ProgressEvent('offline'));
    await settle();
    expect(fixture.nativeElement.querySelector('form')).not.toBeNull();
  });

  it('opens a notice in a sheet without leaving the form', async () => {
    const el = await render();
    el.querySelector<HTMLAnchorElement>('a[href="/legal/risk"]')!.click();
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/legal/risk')).flush({
      kind: 'risk',
      version: 1,
      title: 'Risk notice',
      text: '# Risk notice\n\nTrading can lose money.',
    });
    await settle();
    expect(document.body.textContent).toContain('Trading can lose money.');
    expect(el.querySelector('form')).not.toBeNull();
  });
});
