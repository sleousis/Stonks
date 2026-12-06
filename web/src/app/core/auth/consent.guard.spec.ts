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
) {
  return {
    load: vi.fn(async () => status),
    viaSession: () => via === 'session',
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
    const result = await run(fakeSession('signed-in', [{ kind: 'terms', version: 2 }]), '/orders');
    expect(result).toBeInstanceOf(UrlTree);
    expect(TestBed.inject(Router).serializeUrl(result as UrlTree)).toBe(
      '/login?step=consent&next=%2Forders',
    );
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
