import { DestroyRef, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { provideRouter, Router } from '@angular/router';

import { FormKeeperService } from '../forms/form-keeper.service';
import { ConnectivityService } from '../pwa/connectivity.service';
import { NO_ACCESS_PATH } from './auth.guards';
import { HARD_NAVIGATE } from './hard-navigate';
import { SESSION_PULSE_MS, SESSION_RETRY_MS, SessionPulseService } from './session-pulse.service';
import type { SessionStatus } from './session.service';
import { SessionService } from './session.service';

describe('SessionPulseService (REQ-UX-SEC-7)', () => {
  const status = signal<SessionStatus>('signed-in');
  const me = signal<{ user_id: string } | null>(null);
  let keep: ReturnType<typeof vi.fn>;
  let navigated: string[];
  let load: ReturnType<typeof vi.fn>;
  let destroyers: (() => void)[];
  const restored = signal(0);

  function setup(ms = 30_000): SessionPulseService {
    TestBed.configureTestingModule({
      providers: [
        { provide: SessionService, useValue: { status, me, load } },
        { provide: FormKeeperService, useValue: { keep } },
        { provide: HARD_NAVIGATE, useValue: (url: string) => navigated.push(url) },
        { provide: SESSION_PULSE_MS, useValue: ms },
        { provide: ConnectivityService, useValue: { restored } },
        provideRouter([
          { path: 'users', children: [] },
          { path: 'no-access', children: [] },
          { path: 'landing', children: [], data: { public: true } },
        ]),
      ],
    });
    return TestBed.inject(SessionPulseService);
  }

  const destroyRef = (): DestroyRef =>
    ({ onDestroy: (fn: () => void) => destroyers.push(fn) }) as unknown as DestroyRef;

  beforeEach(() => {
    vi.useFakeTimers();
    status.set('signed-in');
    me.set({ user_id: 'u1' });
    keep = vi.fn();
    navigated = [];
    destroyers = [];
    load = vi.fn().mockResolvedValue('signed-in');
  });

  afterEach(() => {
    for (const fn of destroyers) fn();
    vi.useRealTimers();
  });

  it('asks the server who is signed in at least once a minute', async () => {
    setup().watch(destroyRef());
    await vi.advanceTimersByTimeAsync(30_000);
    expect(load).toHaveBeenCalledWith(true);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(load).toHaveBeenCalledTimes(2);
  });

  it('reloads on the sign-in page when the session ended behind the tab', async () => {
    load.mockImplementation(async () => {
      status.set('signed-out');
      me.set(null);
      return 'signed-out';
    });
    setup().watch(destroyRef());
    await vi.advanceTimersByTimeAsync(30_000);
    // A full page load: no store keeps the person's data on screen.
    expect(navigated.length).toBe(1);
    expect(navigated[0]).toMatch(/^\/login/);
    // What they were typing waits for them (REQ-ACCT-SESS-13).
    expect(keep).toHaveBeenCalledWith('u1');
  });

  it('does nothing while nobody is signed in', async () => {
    status.set('open');
    setup().watch(destroyRef());
    await vi.advanceTimersByTimeAsync(60_000);
    expect(load).not.toHaveBeenCalled();
    expect(navigated).toEqual([]);
  });

  it('keeps the page when the server cannot be reached', async () => {
    load.mockResolvedValue('unreachable');
    setup().watch(destroyRef());
    await vi.advanceTimersByTimeAsync(30_000);
    expect(navigated).toEqual([]);
  });

  describe('a console opened while Stonks is down', () => {
    const answers = (next: SessionStatus) =>
      load.mockImplementation(async () => {
        status.set(next);
        return next;
      });

    beforeEach(() => {
      status.set('unreachable');
      load.mockResolvedValue('unreachable');
    });

    it('asks who is signed in as soon as Stonks answers', async () => {
      setup().watch(destroyRef());
      TestBed.tick();
      expect(load).not.toHaveBeenCalled();
      answers('signed-in');
      restored.update((n) => n + 1);
      TestBed.tick();
      await vi.advanceTimersByTimeAsync(0);
      expect(load).toHaveBeenCalledExactlyOnceWith(true);
      // The page that is up stays: only who is signed in was missing.
      expect(navigated).toEqual([]);
    });

    it('keeps asking every few seconds, also when the loss was too short to notice', async () => {
      setup().watch(destroyRef());
      TestBed.tick();
      await vi.advanceTimersByTimeAsync(SESSION_RETRY_MS);
      expect(load).toHaveBeenCalledTimes(1);
      answers('signed-in');
      await vi.advanceTimersByTimeAsync(SESSION_RETRY_MS);
      expect(load).toHaveBeenCalledTimes(2);
      TestBed.tick();
      // Known again: back to the slow pulse.
      await vi.advanceTimersByTimeAsync(SESSION_RETRY_MS * 3);
      expect(load).toHaveBeenCalledTimes(2);
    });

    it('goes to the sign-in when it turns out nobody is signed in', async () => {
      const pulse = setup();
      await TestBed.inject(Router).navigateByUrl('/users');
      answers('signed-out');
      await pulse.check();
      expect(navigated.length).toBe(1);
      expect(navigated[0]).toMatch(/^\/landing\?next=/);
    });

    it('asks for the second factor when only that is missing', async () => {
      const pulse = setup();
      await TestBed.inject(Router).navigateByUrl('/users');
      answers('mfa-pending');
      await pulse.check();
      expect(navigated[0]).toMatch(/^\/login\?step=code&next=/);
    });

    it('leaves a public page alone', async () => {
      const pulse = setup();
      await TestBed.inject(Router).navigateByUrl('/landing');
      answers('signed-out');
      await pulse.check();
      expect(navigated).toEqual([]);
    });

    it('opens the page it refused while it did not know who was asking', async () => {
      const pulse = setup();
      const router = TestBed.inject(Router);
      await router.navigateByUrl(NO_ACCESS_PATH, { skipLocationChange: true });
      const go = vi.spyOn(router, 'navigateByUrl').mockResolvedValue(true);
      answers('signed-in');
      await pulse.check();
      expect(go).toHaveBeenCalledTimes(1);
    });
  });

  it('stops with the shell', async () => {
    setup().watch(destroyRef());
    for (const fn of destroyers) fn();
    destroyers = [];
    await vi.advanceTimersByTimeAsync(90_000);
    expect(load).not.toHaveBeenCalled();
  });
});
