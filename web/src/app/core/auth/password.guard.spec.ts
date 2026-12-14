import { TestBed } from '@angular/core/testing';
import {
  type ActivatedRouteSnapshot,
  type RouterStateSnapshot,
  Router,
  UrlTree,
  provideRouter,
} from '@angular/router';

import { passwordGuard } from './password.guard';
import { type SessionStatus, SessionService } from './session.service';

function run(status: SessionStatus, due: boolean, url: string) {
  const session = { load: async () => status, passwordChangeDue: () => due };
  TestBed.configureTestingModule({
    providers: [provideRouter([]), { provide: SessionService, useValue: session }],
  });
  return TestBed.runInInjectionContext(() =>
    passwordGuard({} as ActivatedRouteSnapshot, { url } as RouterStateSnapshot),
  );
}

describe('passwordGuard (REQ-ACCT-AUTH-12)', () => {
  it.each(['/lab?tab=runs', '/orders'])('sends %s to the new password step first', async (url) => {
    const result = await run('signed-in', true, url);
    expect(result).toBeInstanceOf(UrlTree);
    expect(TestBed.inject(Router).serializeUrl(result as UrlTree)).toBe(
      `/login?step=new-password&next=${encodeURIComponent(url)}`,
    );
  });

  it('lets everyone else through', async () => {
    expect(await run('signed-in', false, '/lab')).toBe(true);
    TestBed.resetTestingModule();
    expect(await run('open', false, '/lab')).toBe(true);
  });
});
