import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Regular investing'),
    loadComponent: () => import('./plans.page').then((m) => m.PlansPage),
  },
  {
    path: 'new',
    title: msg('New plan'),
    loadComponent: () => import('./plan-setup.page').then((m) => m.PlanSetupPage),
  },
  {
    path: ':id',
    title: msg('Plan'),
    loadComponent: () => import('./plan.page').then((m) => m.PlanPage),
  },
] satisfies Routes;
