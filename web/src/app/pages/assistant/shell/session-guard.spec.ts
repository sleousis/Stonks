import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { signal } from '@angular/core';

import { SessionService } from '../../../core/auth/session.service';
import { tick } from '../../../../testing/http';
import { COPY } from './copy';
import { SessionGuard, SessionSheet } from './session-guard';

describe('SessionGuard', () => {
  let login: ReturnType<typeof vi.fn>;
  let verify: ReturnType<typeof vi.fn>;
  let guard: SessionGuard;

  beforeEach(() => {
    login = vi.fn(async () => 'verify');
    verify = vi.fn(async () => undefined);
    TestBed.configureTestingModule({
      imports: [SessionSheet],
      providers: [
        provideRouter([]),
        SessionGuard,
        {
          provide: SessionService,
          useValue: { login, verify, me: signal({ email: 'ann@example.com' }) },
        },
      ],
    });
    guard = TestBed.inject(SessionGuard);
  });

  it('CHAT-FAIL-13: asks to sign in, and resolves true after the password and the code', async () => {
    const result = guard.reauthenticate();
    expect(guard.open()).toBe(true);
    await guard.submitPassword('ann@example.com', 'pw');
    expect(guard.step()).toBe('code');
    await guard.submitCode('123 456');
    expect(verify).toHaveBeenCalledWith({ code: '123456' });
    expect(await result).toBe(true);
    expect(guard.open()).toBe(false);
  });

  it('CHAT-FAIL-13: dismissing resolves false so the message stays in the box', async () => {
    const result = guard.reauthenticate();
    guard.dismiss();
    expect(await result).toBe(false);
  });

  it('CHAT-FAIL-13: callers at the same time share one sheet', async () => {
    const a = guard.reauthenticate();
    const b = guard.reauthenticate();
    expect(a).toBe(b);
    guard.dismiss();
    expect(await a).toBe(false);
  });

  it('CHAT-FAIL-13: a wrong password says why and keeps the sheet open', async () => {
    login.mockRejectedValueOnce(new Error('Wrong email or password.'));
    void guard.reauthenticate();
    await guard.submitPassword('ann@example.com', 'bad');
    expect(guard.error()).toBe('Wrong email or password.');
    expect(guard.open()).toBe(true);
  });

  it('CHAT-FAIL-13 and CHAT-A11Y-18: the sheet says the message is kept and the code field takes one-time codes', async () => {
    const fixture = TestBed.createComponent(SessionSheet);
    void guard.reauthenticate();
    fixture.detectChanges();
    await tick();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain(COPY['C-ERR-9']);
    await guard.submitPassword('ann@example.com', 'pw');
    fixture.detectChanges();
    expect(el.querySelector('#reauth-code')?.getAttribute('autocomplete')).toBe('one-time-code');
    expect(el.querySelector('#reauth-code')?.getAttribute('inputmode')).toBe('numeric');
  });
});
