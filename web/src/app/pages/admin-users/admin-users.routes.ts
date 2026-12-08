import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

/** Guarded by `adminGuard` in app.routes.ts; the API checks the role too. */
export default [
  {
    path: '',
    title: msg('People'),
    loadComponent: () => import('./admin-users.page').then((m) => m.AdminUsersPage),
  },
] satisfies Routes;
