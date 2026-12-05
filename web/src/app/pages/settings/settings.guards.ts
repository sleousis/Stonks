import { inject } from '@angular/core';
import { type CanActivateFn, Router } from '@angular/router';

/**
 * Settings split by owner (F24). `?tab=system` opens System settings at
 * /ops/settings, and `?tab=risk` your own limits on Going live (F3).
 * Everything else was Display, which lives on Profile now, for every role.
 */
export const settingsMovedGuard: CanActivateFn = (route) => {
  const router = inject(Router);
  const tab = route.queryParamMap.get('tab');
  if (tab === 'system') {
    const queryParams: Record<string, unknown> = { ...route.queryParams };
    delete queryParams['tab'];
    return router.createUrlTree(['/ops/settings'], {
      queryParams,
      fragment: route.fragment ?? undefined,
    });
  }
  if (tab === 'risk') {
    return router.createUrlTree(['/going-live'], { fragment: 'limits' });
  }
  return router.createUrlTree(['/profile'], { fragment: 'display' });
};
