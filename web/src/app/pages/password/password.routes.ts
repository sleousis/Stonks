import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

/** Public and bare (app.routes.ts): self-service password reset by email. */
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
] satisfies Routes;
