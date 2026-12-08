import type { Routes } from '@angular/router';

/** Guarded by `adminGuard` in app.routes.ts; the API checks the role too. */
export default [
  {
    path: '',
    title: 'Audit log',
    loadComponent: () => import('./admin-audit.page').then((m) => m.AdminAuditPage),
  },
] satisfies Routes;
