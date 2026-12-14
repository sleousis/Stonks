import { DestroyRef, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { FormKeeperService } from '../forms/form-keeper.service';
import { HARD_NAVIGATE } from './hard-navigate';
import { SESSION_PULSE_MS, SessionPulseService } from './session-pulse.service';
import type { SessionStatus } from './session.service';
import { SessionService } from './session.service';

describe('SessionPulseService (REQ-UX-SEC-7)', () => {
  const status = signal<SessionStatus>('signed-in');
  const me = signal<{ user_id: string } | null>(null);
  let keep: ReturnType<typeof vi.fn>;
  let navigated: string[];
  let load: ReturnType<typeof vi.fn>;
  let destroyers: (() => void)[];

  function setup(ms = 30_000): SessionPulseService {
    TestBed.configureTestingModule({
      providers: [
        { provide: SessionService, useValue: { status, me, load } },
        { provide: FormKeeperService, useValue: { keep } },
        { provide: HARD_NAVIGATE, useValue: (url: string) => navigated.push(url) },
        { provide: SESSION_PULSE_MS, useValue: ms },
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

  it('stops with the shell', async () => {
    setup().watch(destroyRef());
    for (const fn of destroyers) fn();
    destroyers = [];
    await vi.advanceTimersByTimeAsync(90_000);
    expect(load).not.toHaveBeenCalled();
  });
});
