import { inject } from '@angular/core';
import { type CanActivateFn, Router } from '@angular/router';

import { SessionService } from './session.service';

/**
 * Every app page, after `authGuard`: someone signed in through the browser
 * who has not accepted the current Terms, Privacy notice or Risk notice goes
 * to the consent step of the sign-in page first, and comes back afterwards
 * (open sign-up, 5.8). Anyone else passes; the server has the last word.
 */
export const consentGuard: CanActivateFn = async (_route, state) => {
  const session = inject(SessionService);
  const router = inject(Router);
  const status = await session.load();
  if (status !== 'signed-in' || !session.viaSession()) return true;
  const due = await session.loadConsents();
  if (!due.length) return true;
  return router.createUrlTree(['/login'], { queryParams: { step: 'consent', next: state.url } });
};
