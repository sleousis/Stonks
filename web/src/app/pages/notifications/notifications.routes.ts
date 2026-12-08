import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Notifications'),
    loadComponent: () => import('./notifications.page').then((m) => m.NotificationsPage),
  },
  {
    path: 'price-alerts',
    title: msg('Price alerts'),
    loadComponent: () => import('./price-alerts.page').then((m) => m.PriceAlertsPage),
  },
  {
    path: 'settings',
    title: msg('Alert settings'),
    loadComponent: () => import('./alert-settings.page').then((m) => m.AlertSettingsPage),
  },
] satisfies Routes;
