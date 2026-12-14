import { inject } from '@angular/core';
import { type CanActivateFn, Router } from '@angular/router';

import { SessionService } from './session.service';

/**
 * Every app page, after `authGuard` and before `consentGuard`: someone who
 * signed in with the first password an admin set chooses their own first
 * (REQ-ACCT-AUTH-12). No page is left out, because the server opens none.
 */
export const passwordGuard: CanActivateFn = async (_route, state) => {
  const session = inject(SessionService);
  const router = inject(Router);
  const status = await session.load();
  if (status !== 'signed-in' || !session.passwordChangeDue()) return true;
  return router.createUrlTree(['/login'], {
    queryParams: { step: 'new-password', next: state.url },
  });
};
