import { TestBed } from '@angular/core/testing';
import {
  type ActivatedRouteSnapshot,
  type RouterStateSnapshot,
  Router,
  UrlTree,
  provideRouter,
} from '@angular/router';

import { consentGuard } from './consent.guard';
import { type SessionStatus, SessionService } from './session.service';

function fakeSession(
  status: SessionStatus,
  due: { kind: string; version: number }[],
  via = 'session',
  declined = false,
) {
  return {
    load: vi.fn(async () => status),
    viaSession: () => via === 'session',
    consentDeclined: () => declined,
    loadConsents: vi.fn(async () => due),
  };
}

function run(session: ReturnType<typeof fakeSession>, url = '/lab') {
  TestBed.configureTestingModule({
    providers: [provideRouter([]), { provide: SessionService, useValue: session }],
  });
  return TestBed.runInInjectionContext(() =>
    consentGuard({} as ActivatedRouteSnapshot, { url } as RouterStateSnapshot),
  );
}

describe('consentGuard (REQ-ACCT-SIGNUP-19)', () => {
  it('sends a signed-in person with notices due to the consent step, then back', async () => {
    const result = await run(
      fakeSession('signed-in', [{ kind: 'terms', version: 2 }]),
      '/lab?tab=runs',
    );
    expect(result).toBeInstanceOf(UrlTree);
    expect(TestBed.inject(Router).serializeUrl(result as UrlTree)).toBe(
      '/login?step=consent&next=%2Flab%3Ftab%3Druns',
    );
  });

  it('never stands between a person and closing or stopping (REQ-ACCT-REG-5)', async () => {
    const due = [{ kind: 'risk', version: 2 }];
    for (const url of [
      '/orders',
      '/orders?tab=approvals',
      '/tickets',
      '/ops/halts',
      '/orders/x1',
    ]) {
      TestBed.resetTestingModule();
      expect(await run(fakeSession('signed-in', due), url), url).toBe(true);
    }
    TestBed.resetTestingModule();
    expect(await run(fakeSession('signed-in', due), '/orders-of-others')).toBeInstanceOf(UrlTree);
  });

  it('lets someone who said no read on (REQ-ACCT-REG-6)', async () => {
    const due = [{ kind: 'terms', version: 2 }];
    expect(await run(fakeSession('signed-in', due, 'session', true))).toBe(true);
  });

  it('lets everyone else through', async () => {
    expect(await run(fakeSession('signed-in', []))).toBe(true);
    TestBed.resetTestingModule();
    expect(await run(fakeSession('open', [{ kind: 'terms', version: 1 }]))).toBe(true);
    TestBed.resetTestingModule();
    const token = fakeSession('signed-in', [{ kind: 'terms', version: 1 }], 'token');
    expect(await run(token)).toBe(true);
    expect(token.loadConsents).not.toHaveBeenCalled();
  });
});
