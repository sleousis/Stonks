import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { DestroyRef } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { provideApi } from '../api/provide-api';
import { nextRequest, tick } from '../../testing/http';
import { PendingSignups, SIGNUP_POLL_MS } from './pending-signups';

describe('PendingSignups', () => {
  let http: HttpTestingController;
  let pending: PendingSignups;
  let destroy: () => void;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: SIGNUP_POLL_MS, useValue: 0 },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    pending = TestBed.inject(PendingSignups);
    const callbacks: (() => void)[] = [];
    destroy = () => callbacks.forEach((c) => c());
    pending.watch({ onDestroy: (c: () => void) => callbacks.push(c) } as unknown as DestroyRef);
  });

  afterEach(() => {
    destroy();
    http.verify();
  });

  it('reads how many accounts wait for approval', async () => {
    (await nextRequest(http, '/api/auth/signups/pending')).flush({ count: 3 });
    await tick();
    expect(pending.count()).toBe(3);
  });

  it('keeps the last count when a read fails', async () => {
    (await nextRequest(http, '/api/auth/signups/pending')).flush({ count: 2 });
    await tick();
    const again = pending.refresh();
    (await nextRequest(http, '/api/auth/signups/pending')).flush(
      { title: 'Forbidden', status: 403 },
      { status: 403, statusText: 'Forbidden' },
    );
    await again;
    expect(pending.count()).toBe(2);
  });
});
