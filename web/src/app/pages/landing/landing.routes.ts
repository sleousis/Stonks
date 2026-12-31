import { inject } from '@angular/core';
import { type CanActivateFn, Router, type Routes } from '@angular/router';

import { safeNext } from '../../core/auth/auth.guards';
import { SessionService } from '../../core/auth/session.service';
import { msg } from '../../core/i18n/translate';

/**
 * The landing page is for signed-out visitors. Someone signed in goes
 * straight on (home, or where they were heading); someone half way through
 * sign-in goes to the second-factor step.
 */
export const landingGuard: CanActivateFn = async (route) => {
  const session = inject(SessionService);
  const router = inject(Router);
  const status = await session.load();
  const next = safeNext(route.queryParamMap.get('next'));
  if (status === 'signed-in') return router.parseUrl(next);
  if (status === 'mfa-pending') {
    return router.createUrlTree(['/login'], { queryParams: { step: 'code', next } });
  }
  return true;
};

export default [
  {
    path: '',
    title: msg('From idea to live trade'),
    canActivate: [landingGuard],
    loadComponent: () => import('./landing.page').then((m) => m.LandingPage),
  },
] satisfies Routes;
