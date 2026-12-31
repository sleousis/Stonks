import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

/** Guarded by `adminGuard` in app.routes.ts; the API checks the role too. */
export default [
  {
    path: '',
    title: msg('Audit log'),
    loadComponent: () => import('./admin-audit.page').then((m) => m.AdminAuditPage),
  },
] satisfies Routes;
