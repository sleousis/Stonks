import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

/** Public and bare (app.routes.ts): self-service password reset by email, and invites. */
export default [
  { path: '', pathMatch: 'full', redirectTo: 'forgot' },
  {
    path: 'forgot',
    title: msg('Reset your password'),
    loadComponent: () => import('./forgot.page').then((m) => m.ForgotPasswordPage),
  },
  {
    path: 'reset',
    title: msg('Choose a new password'),
    loadComponent: () => import('./reset.page').then((m) => m.ResetPasswordPage),
  },
  {
    // The one-time link of a person an admin added (REQ-UX-HELP-8).
    path: 'invite',
    title: msg('Choose your password'),
    data: { kind: 'invite' },
    loadComponent: () => import('./reset.page').then((m) => m.ResetPasswordPage),
  },
] satisfies Routes;
