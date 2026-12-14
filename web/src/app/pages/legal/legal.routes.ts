import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

/** Public: the notices a stranger accepts before an account exists, and the contact page. */
export default [
  { path: '', pathMatch: 'full', redirectTo: 'terms' },
  {
    // Before :kind, which would take "contact" as a document.
    path: 'contact',
    title: msg('Contact'),
    loadComponent: () => import('./contact.page').then((m) => m.ContactPage),
  },
  {
    path: ':kind',
    title: msg('Notices'),
    loadComponent: () => import('./legal.page').then((m) => m.LegalPage),
  },
] satisfies Routes;
