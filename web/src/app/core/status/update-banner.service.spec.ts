import { DestroyRef, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { DeploysService } from '../../api/deploys.service';
import { SessionService } from '../auth/session.service';
import { ConsoleEventsService } from '../live/console-events.service';
import { UPDATE_AWAY_MS, UPDATE_POLL_MS, UpdateBannerService } from './update-banner.service';

describe('UpdateBannerService (REQ-OPS-CD-30)', () => {
  const canRead = signal(false);
  const me = signal<{ role: string } | null>(null);
  const connected = signal(false);
  const listeners = new Map<string, () => void>();
  const banner = vi.fn();
  const up = {
    text: 'Stonks is updating.',
    since: '2026-12-15T10:00:00Z',
    eta_seconds: 60,
    until: '2026-12-15T10:06:00Z',
  };
  let svc: UpdateBannerService;

  beforeEach(() => {
    vi.useFakeTimers();
    canRead.set(false);
    me.set({ role: 'viewer' });
    connected.set(false);
    listeners.clear();
    banner.mockReset().mockResolvedValue(null);
    TestBed.configureTestingModule({
      providers: [
        { provide: DeploysService, useValue: { banner } },
        { provide: SessionService, useValue: { canRead, me } },
        {
          provide: ConsoleEventsService,
          useValue: {
            connected,
            start: vi.fn(),
            on: (topic: string, fn: () => void) => {
              listeners.set(topic, fn);
              return () => listeners.delete(topic);
            },
          },
        },
      ],
    });
    svc = TestBed.inject(UpdateBannerService);
    svc.watch(TestBed.inject(DestroyRef));
  });

  afterEach(() => {
    TestBed.resetTestingModule();
    vi.useRealTimers();
  });

  it('reads the banner as soon as the server says it moved', async () => {
    canRead.set(true);
    TestBed.tick();
    await vi.advanceTimersByTimeAsync(0);
    expect(svc.banner()).toBeNull();
    banner.mockResolvedValue(up);
    listeners.get('update')!();
    await vi.advanceTimersByTimeAsync(0);
    expect(svc.banner()).toEqual(up);
    expect(svc.recentlyAnnounced()).toBe(true);
    expect(svc.recentlyAnnounced(Date.now() + UPDATE_AWAY_MS)).toBe(false);
  });

  it('asks every 30 s only while no event stream is connected', async () => {
    canRead.set(true);
    TestBed.tick();
    await vi.advanceTimersByTimeAsync(0);
    expect(banner).toHaveBeenCalledTimes(1);
    connected.set(true);
    await vi.advanceTimersByTimeAsync(UPDATE_POLL_MS);
    expect(banner).toHaveBeenCalledTimes(1);
    connected.set(false);
    await vi.advanceTimersByTimeAsync(UPDATE_POLL_MS);
    expect(banner).toHaveBeenCalledTimes(2);
  });

  it('never asks for a deputy, whose page has no place for it (REQ-OPS-ABS-2)', async () => {
    me.set({ role: 'deputy' });
    canRead.set(true);
    TestBed.tick();
    await vi.advanceTimersByTimeAsync(UPDATE_POLL_MS);
    expect(banner).not.toHaveBeenCalled();
  });

  it('keeps the banner when Stonks has already gone away, and clears it at sign-out', async () => {
    canRead.set(true);
    banner.mockResolvedValue(up);
    TestBed.tick();
    await vi.advanceTimersByTimeAsync(0);
    banner.mockRejectedValue(new Error('gone'));
    await vi.advanceTimersByTimeAsync(UPDATE_POLL_MS);
    expect(svc.banner()).toEqual(up);
    canRead.set(false);
    TestBed.tick();
    expect(svc.banner()).toBeNull();
    expect(svc.recentlyAnnounced()).toBe(false);
  });
});
