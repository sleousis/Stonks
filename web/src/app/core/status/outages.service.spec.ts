import { DestroyRef, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { HealthService } from '../../api/health.service';
import { SessionService } from '../auth/session.service';
import { OUTAGE_POLL_MS, OutagesService } from './outages.service';

describe('OutagesService (REQ-UX-RESIL-8)', () => {
  const canRead = signal(false);
  const down = { key: 'vendor', name: 'Data', message: 'x', since: '2026-12-13T13:02:00Z' };
  const outages = vi.fn();
  let svc: OutagesService;

  beforeEach(() => {
    vi.useFakeTimers();
    canRead.set(false);
    outages.mockReset().mockResolvedValue({ checked_at: '', outages: [down] });
    TestBed.configureTestingModule({
      providers: [
        { provide: HealthService, useValue: { outages } },
        { provide: SessionService, useValue: { canRead } },
      ],
    });
    svc = TestBed.inject(OutagesService);
    svc.watch(TestBed.inject(DestroyRef));
  });

  afterEach(() => {
    TestBed.resetTestingModule();
    vi.useRealTimers();
  });

  it('asks once someone is signed in, then each minute, and clears at sign-out', async () => {
    TestBed.tick();
    await vi.advanceTimersByTimeAsync(OUTAGE_POLL_MS);
    expect(outages).not.toHaveBeenCalled();
    canRead.set(true);
    TestBed.tick();
    await vi.advanceTimersByTimeAsync(0);
    expect(svc.outages()).toEqual([down]);

    outages.mockRejectedValueOnce(new Error('gone'));
    await vi.advanceTimersByTimeAsync(OUTAGE_POLL_MS);
    expect(outages).toHaveBeenCalledTimes(2);
    expect(svc.outages()).toEqual([down]);

    canRead.set(false);
    TestBed.tick();
    expect(svc.outages()).toEqual([]);
  });
});
