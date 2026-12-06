import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Location } from '@angular/common';
import { ActivatedRoute, Router, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { problem } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { SignupVerifyPage } from './verify.page';

describe('SignupVerifyPage (5.5, REQ-ACCT-SIGNUP-10/11)', () => {
  let fixture: ComponentFixture<SignupVerifyPage>;
  let controller: HttpTestingController;
  let navigate: ReturnType<typeof vi.spyOn>;
  let replace: ReturnType<typeof vi.spyOn>;

  function setup(fragment: string | null) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ActivatedRoute, useValue: { snapshot: { fragment } } },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    replace = vi.spyOn(TestBed.inject(Location), 'replaceState');
    fixture = TestBed.createComponent(SignupVerifyPage);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  afterEach(() => controller.verify());

  async function settle() {
    await tick();
    await tick();
    fixture.detectChanges();
  }

  function button(el: HTMLElement, text: string) {
    return Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.includes(text))!;
  }

  it('spends nothing on open: a mail scanner sees only a button', async () => {
    const el = setup('t=tok123');
    await settle();
    expect(el.querySelector('h1')?.textContent?.trim()).toBe('Confirm your email');
    expect(button(el, 'Confirm my email')).toBeTruthy();
    // The token leaves the address bar once read.
    expect(replace).toHaveBeenCalledWith('/signup/verify');
  });

  it('confirms on the tap, then offers sign-in without signing in', async () => {
    const el = setup('t=tok123');
    button(el, 'Confirm my email').click();
    const req = await nextRequest(controller, '/api/auth/signup/verify', 'POST');
    expect(req.request.body).toEqual({ token: 'tok123' });
    req.flush({ status: 'verified' });
    await settle();
    expect(el.textContent).toContain('Email confirmed. Sign in to set up your authenticator app.');
    expect(el.querySelector('a[href="/login"]')).not.toBeNull();
  });

  it('moves to the waiting page in approval mode', async () => {
    const el = setup('t=tok');
    button(el, 'Confirm my email').click();
    (await nextRequest(controller, '/api/auth/signup/verify', 'POST')).flush({
      status: 'awaiting_approval',
    });
    await settle();
    expect(navigate).toHaveBeenCalledWith(['/signup/waiting']);
  });

  it('says a used link was used (D13)', async () => {
    const el = setup('t=tok');
    button(el, 'Confirm my email').click();
    (await nextRequest(controller, '/api/auth/signup/verify', 'POST')).flush(
      problem(400, 'link_used: already used'),
      { status: 400, statusText: 'Bad Request' },
    );
    await settle();
    expect(el.textContent).toContain('This link was already used.');
  });

  it('offers a new link for an expired or replaced one (D14)', async () => {
    const el = setup('t=tok');
    button(el, 'Confirm my email').click();
    (await nextRequest(controller, '/api/auth/signup/verify', 'POST')).flush(
      problem(400, 'link_invalid: expired'),
      { status: 400, statusText: 'Bad Request' },
    );
    await settle();
    expect(el.textContent).toContain('This link has expired or was replaced by a newer one.');
    const email = el.querySelector<HTMLInputElement>('#verify-email')!;
    email.value = 'ana@example.com';
    email.dispatchEvent(new Event('input'));
    await settle();
    button(el, 'Send new link').click();
    const req = await nextRequest(controller, '/api/auth/signup/resend', 'POST');
    expect(req.request.body).toEqual({ email: 'ana@example.com' });
    req.flush(null, { status: 202, statusText: 'Accepted' });
    await settle();
  });

  it('treats a link without a token as expired', async () => {
    const el = setup(null);
    await settle();
    expect(el.textContent).toContain('This link has expired');
  });
});
