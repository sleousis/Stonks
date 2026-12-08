import { inject } from '@angular/core';
import { Router, type Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Profile'),
    loadComponent: () => import('./profile.page').then((m) => m.ProfilePage),
  },
  {
    // The real-money settings are sections of the portfolio's Going live page
    // now (F3). Old links keep working, the section they named included.
    path: 'live/:id',
    redirectTo: ({ params, fragment }) =>
      inject(Router).createUrlTree(['/going-live'], {
        queryParams: { portfolio: params['id'] },
        fragment: fragment ?? undefined,
      }),
  },
] satisfies Routes;
