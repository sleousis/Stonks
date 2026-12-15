import type { Routes } from '@angular/router';

import { adminGuard } from '../../core/auth/auth.guards';
import { msg } from '../../core/i18n/translate';
import { confirmLeaveSettings } from '../settings/settings-draft';

export default [
  { path: '', pathMatch: 'full', redirectTo: 'halts' },
  {
    // Portfolio > Stop and resume, for every role (F33).
    path: 'halts',
    title: msg('Stop and resume'),
    loadComponent: () => import('./halts.page').then((m) => m.HaltsPage),
  },
  {
    // System > Halts: the same page, every scope, for admins.
    path: 'halts/all',
    canActivate: [adminGuard],
    title: msg('Halts'),
    data: { scope: 'all' },
    loadComponent: () => import('./halts.page').then((m) => m.HaltsPage),
  },
  {
    path: 'schedule',
    canActivate: [adminGuard],
    title: msg('Schedule and backups'),
    loadComponent: () => import('./schedule.page').then((m) => m.SchedulePage),
  },
  {
    // Every background job and its live progress. Admins see everyone's,
    // others their own (the API decides), so no guard.
    path: 'jobs',
    title: msg('Jobs'),
    loadComponent: () => import('./jobs.page').then((m) => m.JobsPage),
  },
  {
    // Automatic updates on the home PC (REQ-OPS-CD-26), admins only.
    path: 'deploys',
    canActivate: [adminGuard],
    title: msg('Deploys'),
    loadComponent: () => import('./deploys.page').then((m) => m.DeploysPage),
  },
  {
    // The app's last log lines, redacted (REQ-OPS-OBS-8), admins only.
    path: 'logs',
    canActivate: [adminGuard],
    title: msg('Logs'),
    loadComponent: () => import('./logs.page').then((m) => m.LogsPage),
  },
  {
    // Everyone reads the flags and the prices set aside (REQ-DATA-QUAL-17).
    path: 'data-quality',
    title: msg('Data quality'),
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
    title: msg('System settings'),
    data: { section: 'system' },
    loadComponent: () => import('../settings/settings.page').then((m) => m.SettingsPage),
  },
] satisfies Routes;
