import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { Router } from '@angular/router';

import type { MeView } from '../../api/models';
import { FormKeeperService } from '../forms/form-keeper.service';
import { HARD_NAVIGATE } from './hard-navigate';
import { IDLE_WARN_MS, IdleService, idlePhase } from './idle.service';
import { SessionService } from './session.service';

const HOUR = 3_600_000;

describe('idlePhase', () => {
  const idle = 12 * HOUR;

  it('is active until 2 minutes before the idle limit', () => {
    expect(idlePhase(0, idle - IDLE_WARN_MS - 1, idle)).toEqual({
      phase: 'active',
      leftMs: IDLE_WARN_MS + 1,
    });
  });

  it('warns in the last 2 minutes', () => {
    expect(idlePhase(0, idle - IDLE_WARN_MS, idle)).toEqual({
      phase: 'warn',
      leftMs: IDLE_WARN_MS,
    });
    expect(idlePhase(0, idle - 1000, idle)).toEqual({ phase: 'warn', leftMs: 1000 });
  });

  it('expires at the limit and after it (a laptop that slept)', () => {
    expect(idlePhase(0, idle, idle).phase).toBe('expired');
    expect(idlePhase(0, idle * 3, idle)).toEqual({ phase: 'expired', leftMs: 0 });
  });
});

describe('IdleService', () => {
  const me = signal<MeView | null>(null);
  let navigated: string[];
  let logout: ReturnType<typeof vi.fn>;
  let load: ReturnType<typeof vi.fn>;
  let now: number;

  function setup(seconds: number | null = 12 * 3600): IdleService {
    me.set({
      user_id: 'u1',
      email: null,
      display_name: 'Ann',
      role: 'trader',
      via: 'session',
      scopes: [],
      mfa_enrolled: true,
      mfa_fresh: false,
      idle_sign_out_seconds: seconds,
    } as MeView);
    TestBed.configureTestingModule({
      providers: [
        { provide: SessionService, useValue: { me, logout, load } },
        { provide: HARD_NAVIGATE, useValue: (url: string) => navigated.push(url) },
      ],
    });
    const service = TestBed.inject(IdleService);
    service.clock = () => now;
    return service;
  }

  beforeEach(() => {
    localStorage.clear();
    navigated = [];
    logout = vi.fn().mockResolvedValue(undefined);
    load = vi.fn().mockResolvedValue('signed-in');
    now = 1_000_000;
  });

  it('warns 2 minutes ahead and signs out at the limit', async () => {
    const service = setup();
    service.activity();
    now += 12 * HOUR - IDLE_WARN_MS;
    service.check();
    expect(service.warning()).toBe(true);
    expect(service.secondsLeft()).toBe(120);
    now += IDLE_WARN_MS;
    await service.check();
    expect(logout).toHaveBeenCalledWith('/login?idle=1');
  });

  it('comes back to the same page after sign-in, with what was typed kept (REQ-ACCT-SESS-13)', async () => {
    const service = setup();
    vi.spyOn(TestBed.inject(Router), 'url', 'get').mockReturnValue('/orders/new?side=buy');
    const keep = vi.spyOn(TestBed.inject(FormKeeperService), 'keep');
    service.activity();
    now += 12 * HOUR;
    await service.check();
    expect(keep).toHaveBeenCalledBefore(logout);
    expect(logout).toHaveBeenCalledWith('/login?idle=1&next=%2Forders%2Fnew%3Fside%3Dbuy');
  });

  it('Stay signed in keeps the session and asks the server, so it is touched', async () => {
    const service = setup();
    service.activity();
    now += 12 * HOUR - 60_000;
    service.check();
    expect(service.warning()).toBe(true);
    await service.stay();
    expect(service.warning()).toBe(false);
    expect(load).toHaveBeenCalledWith(true);
    now += 11 * HOUR;
    await service.check();
    expect(logout).not.toHaveBeenCalled();
  });

  it('passive activity does not dismiss the warning: Stay signed in does', () => {
    const service = setup();
    service.activity();
    now += 12 * HOUR - 60_000;
    service.check();
    service.activity();
    expect(service.warning()).toBe(true);
  });

  it('activity in another tab counts', () => {
    const service = setup();
    service.activity();
    now += 12 * HOUR - 60_000;
    localStorage.setItem('stonks.lastActivity', String(now));
    service.check();
    expect(service.warning()).toBe(false);
  });

  it('never runs for an API token (no idle limit)', async () => {
    const service = setup(null);
    service.activity();
    now += 100 * HOUR;
    await service.check();
    expect(service.warning()).toBe(false);
    expect(logout).not.toHaveBeenCalled();
  });
});
