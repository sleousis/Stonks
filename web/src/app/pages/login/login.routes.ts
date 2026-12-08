import type { Routes } from '@angular/router';

import { guestGuard } from '../../core/auth/auth.guards';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Sign in'),
    canActivate: [guestGuard],
    loadComponent: () => import('./login.page').then((m) => m.LoginPage),
  },
] satisfies Routes;
