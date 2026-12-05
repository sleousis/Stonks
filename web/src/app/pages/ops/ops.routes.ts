import type { Routes } from '@angular/router';

import { adminGuard } from '../../core/auth/auth.guards';
import { confirmLeaveSettings } from '../settings/settings-draft';

export default [
  { path: '', pathMatch: 'full', redirectTo: 'halts' },
  {
    // Portfolio > Stop and resume, for every role (F33).
    path: 'halts',
    title: 'Stop and resume',
    loadComponent: () => import('./halts.page').then((m) => m.HaltsPage),
  },
  {
    // System > Halts: the same page, every scope, for admins.
    path: 'halts/all',
    canActivate: [adminGuard],
    title: 'Halts',
    data: { scope: 'all' },
    loadComponent: () => import('./halts.page').then((m) => m.HaltsPage),
  },
  {
    path: 'schedule',
    canActivate: [adminGuard],
    title: 'Schedule and backups',
    loadComponent: () => import('./schedule.page').then((m) => m.SchedulePage),
  },
  {
    path: 'data-quality',
    canActivate: [adminGuard],
    title: 'Data quality',
    loadComponent: () => import('./data-quality.page').then((m) => m.DataQualityPage),
  },
  // Model versions moved under Strategies (F62).
  { path: 'models', pathMatch: 'full', redirectTo: '/strategies/models' },
  {
    // Moved from Account > Settings (F24): the server's setup, admins only.
    path: 'settings',
    canActivate: [adminGuard],
    // Unsaved edits ask before leaving (F91).
    canDeactivate: [confirmLeaveSettings],
    title: 'System settings',
    data: { section: 'system' },
    loadComponent: () => import('../settings/settings.page').then((m) => m.SettingsPage),
  },
] satisfies Routes;
