import type { Routes } from '@angular/router';

import { guestGuard } from '../../core/auth/auth.guards';

/** Public and bare (app.routes.ts): a stranger creates an account here. */
export default [
  {
    path: '',
    pathMatch: 'full',
    title: 'Create account',
    canActivate: [guestGuard],
    loadComponent: () => import('./signup.page').then((m) => m.SignupPage),
  },
  {
    path: 'sent',
    title: 'Check your email',
    loadComponent: () => import('./sent.page').then((m) => m.SignupSentPage),
  },
  {
    path: 'verify',
    title: 'Confirm your email',
    loadComponent: () => import('./verify.page').then((m) => m.SignupVerifyPage),
  },
  {
    path: 'waiting',
    title: 'Waiting for approval',
    loadComponent: () => import('./waiting.page').then((m) => m.SignupWaitingPage),
  },
] satisfies Routes;
