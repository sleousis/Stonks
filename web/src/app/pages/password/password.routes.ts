import type { Routes } from '@angular/router';

/** Public and bare (app.routes.ts): self-service password reset by email. */
export default [
  { path: '', pathMatch: 'full', redirectTo: 'forgot' },
  {
    path: 'forgot',
    title: 'Reset your password',
    loadComponent: () => import('./forgot.page').then((m) => m.ForgotPasswordPage),
  },
  {
    path: 'reset',
    title: 'Choose a new password',
    loadComponent: () => import('./reset.page').then((m) => m.ResetPasswordPage),
  },
] satisfies Routes;
