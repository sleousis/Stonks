import type { Routes } from '@angular/router';

import { guestGuard } from '../../core/auth/auth.guards';
import { msg } from '../../core/i18n/translate';

/** Public and bare (app.routes.ts): a stranger creates an account here. */
export default [
  {
    path: '',
    pathMatch: 'full',
    title: msg('Create account'),
    canActivate: [guestGuard],
    loadComponent: () => import('./signup.page').then((m) => m.SignupPage),
  },
  {
    path: 'sent',
    title: msg('Check your email'),
    loadComponent: () => import('./sent.page').then((m) => m.SignupSentPage),
  },
  {
    path: 'verify',
    title: msg('Confirm your email'),
    loadComponent: () => import('./verify.page').then((m) => m.SignupVerifyPage),
  },
  {
    path: 'waiting',
    title: msg('Waiting for approval'),
    loadComponent: () => import('./waiting.page').then((m) => m.SignupWaitingPage),
  },
] satisfies Routes;
